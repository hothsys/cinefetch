import asyncio
import json
import os
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import MutableHeaders

from app import config, logger
from app.importer import run_import_job
from app.ios_device import is_afc_path, parse_afc_path, scan_ios_device
from app.models import ImportRequest
from app.quicktime import is_available, open_stream
from app.ranges import RangeNotSatisfiable, parse_range
from app.scanner import scan_volume
from app.security import LocalRequestMiddleware
from app.thumbnails import NoPreview, get_thumbnail, purge_legacy_layout
from app.volumes import list_volumes, volume_events

log = logger.get("server")


@asynccontextmanager
async def lifespan(app: FastAPI):
    removed = purge_legacy_layout()
    if removed:
        log.info("Removed %d thumbnails from the old cache layout", removed)
    yield


app = FastAPI(title=config.NAME, lifespan=lifespan)


class AccessLogMiddleware:
    """Logs API timings and keeps the browser from caching static assets.

    Pure ASGI, not BaseHTTPMiddleware: BaseHTTPMiddleware re-buffers every
    chunk of a streaming response, which costs throughput on the /api/file
    video streams. Here chunks pass straight through and the timing is
    logged when the final body chunk goes out.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope["path"]
        start = time.time()
        status = 0

        async def send_logged(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                if path.startswith("/static/"):
                    headers = MutableHeaders(raw=message["headers"])
                    headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
            elif message["type"] == "http.response.body" and not message.get("more_body"):
                elapsed = time.time() - start
                if path.startswith("/api/"):
                    log.info("%s %s → %d (%.2fs)", scope["method"], path, status, elapsed)
                    if elapsed > 5:
                        log.warning(
                            "Slow /api response: %s %s took %.2fs", scope["method"], path, elapsed
                        )
            await send(message)

        await self.app(scope, receive, send_logged)


# The last middleware added runs first, so refused requests are still logged.
app.add_middleware(LocalRequestMiddleware)
app.add_middleware(AccessLogMiddleware)


#: Set at import so /api/health can prove which process answered.
STARTED_AT = time.time()

STATIC_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static")

_import_jobs: dict[str, dict] = {}


@app.get("/api/health")
async def api_health():
    """Liveness probe. started_at lets the e2e harness tell its own freshly
    launched server from one that was already running on the port."""
    return {"status": "ok", "started_at": STARTED_AT}


@app.get("/api/volumes")
async def api_volumes():
    volumes = await list_volumes()
    return {"volumes": [v.model_dump() for v in volumes]}


@app.get("/api/volumes/stream")
async def api_volumes_stream():
    async def generate():
        volumes = await list_volumes()
        yield f"data: {json.dumps([v.model_dump() for v in volumes])}\n\n"
        async for volumes in volume_events():
            yield f"data: {json.dumps([v.model_dump() for v in volumes])}\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


@app.get("/api/scan")
async def api_scan(volume: str = Query(...)):
    skipped = {"folders": 0, "files": 0, "linked": 0}
    if is_afc_path(volume):
        try:
            udid, _ = parse_afc_path(volume)
        except ValueError:
            return Response(status_code=400, content="Invalid volume path")
        scanner = scan_ios_device(udid, skipped)
    elif os.path.isdir(volume):
        scanner = scan_volume(volume, skipped)
    else:
        return Response(status_code=400, content="Invalid volume path")

    log.info("Scan started: %s", volume)

    async def generate():
        total = 0
        async for batch in scanner:
            total += len(batch)
            yield f"data: {json.dumps({'files': [f.model_dump() for f in batch], 'scanned_so_far': total})}\n\n"
        log.info("Scan complete: %d files from %s", total, volume)
        if any(skipped.values()):
            log.warning("Scan left %s unchecked from %s", skipped, volume)
        done = {
            "total": total,
            "skipped_folders": skipped["folders"],
            "skipped_files": skipped["files"],
            "linked_folders": skipped["linked"],
        }
        yield f"event: done\ndata: {json.dumps(done)}\n\n"

    return StreamingResponse(
        generate(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"}
    )


@app.get("/api/trashed")
async def api_trashed(volume: str = Query(...)):
    """Return the authoritative set of trashed (deleted) file paths for an iOS
    device as full afc:// paths, refreshing from the device if its photo DB
    changed. The frontend calls this after a scan to prune deleted photos."""
    if not is_afc_path(volume):
        return {"trashed": []}
    try:
        udid, _ = parse_afc_path(volume)
    except ValueError:
        return {"trashed": []}
    from app.ios_device import get_trashed_set, make_afc_path

    try:
        paths = await get_trashed_set(udid)
    except Exception:
        log.warning("Deleted-photo check failed", exc_info=True)
        return JSONResponse({"error": "Could not check for deleted photos"}, status_code=502)
    return {"trashed": [make_afc_path(udid, p) for p in paths]}


@app.get("/api/subtypes")
async def api_subtypes(volume: str = Query(...)):
    """Return Live Photo / Slow-motion / Timelapse labels for iOS device
    assets, keyed by full afc:// path with no extension (like /api/trashed)
    so a Live Photo's still and paired .MOV both resolve to the same label."""
    if not is_afc_path(volume):
        return {"subtypes": {}}
    try:
        udid, _ = parse_afc_path(volume)
    except ValueError:
        return {"subtypes": {}}
    from app.ios_device import get_subtype_map, make_afc_path

    try:
        mapping = await get_subtype_map(udid)
    except Exception:
        return {"subtypes": {}}
    return {"subtypes": {make_afc_path(udid, p): label for p, label in mapping.items()}}


@app.get("/api/metadata")
async def api_metadata(path: str = Query(...), subtype: str = Query("")):
    if not is_afc_path(path) and not os.path.isfile(path):
        return Response(status_code=404, content="File not found")
    from app.metadata import get_file_metadata

    try:
        return await get_file_metadata(path, subtype or None)
    except Exception:
        log.warning("Metadata unavailable: %s", path)
        return Response(status_code=404, content="Device disconnected or file unavailable")


@app.post("/api/reveal")
async def api_reveal(path: str = Query(...)):
    """Open a local folder in Finder (the import panel's output folder)."""
    import subprocess

    if not os.path.isdir(path):
        return Response(status_code=404, content="Folder not found")
    await asyncio.to_thread(subprocess.run, ["open", path])
    return {"status": "ok"}


MIME_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".heic": "image/heic",
    ".heif": "image/heif",
    ".tiff": "image/tiff",
    ".tif": "image/tiff",
    ".dng": "image/x-adobe-dng",
    ".arw": "image/x-sony-arw",
    ".nef": "image/x-nikon-nef",
    ".cr2": "image/x-canon-cr2",
    ".cr3": "image/x-canon-cr3",
    ".raf": "image/x-fuji-raf",
    ".orf": "image/x-olympus-orf",
    ".rw2": "image/x-panasonic-rw2",
    ".mov": "video/quicktime",
    ".mp4": "video/mp4",
    ".mts": "video/mp2t",
    ".avi": "video/x-msvideo",
}


@app.get("/api/debug/pool")
async def api_debug_pool():
    """Localhost-only snapshot of the phone connection pool, the thumbnail
    semaphores, and pending asyncio tasks, for diagnosing wedges (#92)."""
    from app.afc_pool import pool_stats
    from app.thumbnails import semaphore_stats

    tasks: dict[str, int] = {}
    for task in asyncio.all_tasks():
        coro = task.get_coro()
        name = getattr(coro, "__qualname__", None) or task.get_name()
        tasks[name] = tasks.get(name, 0) + 1
    return {"pools": pool_stats(), "semaphores": semaphore_stats(), "tasks": tasks}


@app.post("/api/stream-quicktime")
async def api_stream_quicktime(path: str = Query(...)):
    """Open a video in QuickTime Player as a stream from /api/file (nothing is copied)."""
    try:
        await asyncio.to_thread(open_stream, path)
    except RuntimeError as e:
        # The detail stays in the log; the response carries a fixed message.
        log.warning("QuickTime stream failed: %s", e)
        return Response(status_code=502, content="Could not open QuickTime Player")
    return {"status": "ok"}


@app.get("/api/stream-quicktime/available")
async def api_stream_quicktime_available():
    """Whether QuickTime Player is installed, so the menu can grey the option out."""
    return {"available": is_available()}


@app.get("/api/file")
async def api_file(request: Request, path: str = Query(...)):
    ext = os.path.splitext(path)[1].lower()
    content_type = MIME_TYPES.get(ext, "application/octet-stream")

    if is_afc_path(path):
        from app.ios_device import get_ios_file_size, stream_ios_file

        try:
            file_size = await get_ios_file_size(path)
        except Exception:
            log.warning("File unavailable: %s", path)
            return Response(status_code=404, content="Device disconnected or file unavailable")

        # Browsers need Range support to start playback and seek: iPhone MOVs keep
        # their index at the end of the file.
        try:
            span = parse_range(request.headers.get("range"), file_size)
        except RangeNotSatisfiable:
            return Response(
                status_code=416,
                headers={"Content-Range": f"bytes */{file_size}", "Accept-Ranges": "bytes"},
            )
        headers = {"Cache-Control": "max-age=300", "Accept-Ranges": "bytes"}
        if span is None:
            headers["Content-Length"] = str(file_size)
            return StreamingResponse(
                stream_ios_file(path), media_type=content_type, headers=headers
            )
        start, end = span
        headers["Content-Length"] = str(end - start + 1)
        headers["Content-Range"] = f"bytes {start}-{end}/{file_size}"
        return StreamingResponse(
            stream_ios_file(path, start, end),
            status_code=206,
            media_type=content_type,
            headers=headers,
        )

    if not os.path.isfile(path):
        return Response(status_code=404, content="File not found")
    return FileResponse(path, media_type=content_type, headers={"Cache-Control": "max-age=300"})


@app.get("/api/thumbnail")
async def api_thumbnail(path: str = Query(...), size: int = Query(300), year: int = Query(0)):
    if not is_afc_path(path) and not os.path.isfile(path):
        return Response(status_code=404, content="File not found")
    try:
        data = await get_thumbnail(path, size, year or None)
    except NoPreview:
        # Not cached anywhere: a later request tries again. The page draws its own placeholder.
        return Response(status_code=404, content="No preview")
    except Exception:
        log.warning("Thumbnail unavailable: %s", path)
        return Response(status_code=404, content="Device disconnected or file unavailable")
    # Safe to cache: the frontend appends a per-session cache-buster (?v=...),
    # so a new session fetches fresh while scroll-back within a session is instant.
    return Response(
        content=data, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"}
    )


@app.post("/api/clear-cache")
async def api_clear_cache():
    from app.thumbnails import clear_disk_cache

    removed = await asyncio.to_thread(clear_disk_cache)
    log.info("Thumbnail cache cleared: %d files removed", removed)
    return {"removed": removed}


@app.post("/api/import")
async def api_import(request: ImportRequest):
    log.info("Import started: %d files -> %s", len(request.files), request.output_dir)
    job_id = str(uuid.uuid4())
    queue = asyncio.Queue()
    cancel_event = asyncio.Event()

    task = asyncio.create_task(run_import_job(request, queue, cancel_event))
    _import_jobs[job_id] = {"task": task, "queue": queue, "cancel": cancel_event}
    return {"job_id": job_id}


@app.get("/api/import/{job_id}/progress")
async def api_import_progress(job_id: str):
    job = _import_jobs.get(job_id)
    if not job:
        return Response(status_code=404, content="Job not found")

    async def generate():
        queue = job["queue"]
        while True:
            try:
                progress = await asyncio.wait_for(queue.get(), timeout=30)
                yield f"data: {json.dumps(progress.model_dump())}\n\n"
                if progress.status in (
                    "completed",
                    "completed_with_errors",
                    "completed_with_warnings",
                    "cancelled",
                    "error",
                ):
                    yield f"event: done\ndata: {json.dumps(progress.model_dump())}\n\n"
                    _import_jobs.pop(job_id, None)
                    return
            except asyncio.TimeoutError:
                yield ": keepalive\n\n"

    return StreamingResponse(generate(), media_type="text/event-stream")


@app.post("/api/import/{job_id}/cancel")
async def api_import_cancel(job_id: str):
    job = _import_jobs.get(job_id)
    if not job:
        return Response(status_code=404, content="Job not found")
    job["cancel"].set()
    return {"status": "cancelling"}


@app.get("/api/validate-path")
async def api_validate_path(path: str = Query(...)):
    exists = os.path.isdir(path)
    writable = os.access(path, os.W_OK) if exists else False
    parent = os.path.dirname(path)
    parent_writable = os.path.isdir(parent) and os.access(parent, os.W_OK) if not exists else False
    return {"exists": exists, "writable": writable, "can_create": parent_writable}


@app.get("/api/default-output-dir")
async def api_default_output_dir():
    from pathlib import Path

    pictures = Path.home() / "Pictures"
    return {"path": str(pictures)}


@app.get("/api/pick-directory")
async def api_pick_directory(start: str = Query(None)):
    def _pick():
        import subprocess
        from pathlib import Path

        start_dir = start or str(Path.home() / "Pictures")
        # Ensure the starting directory exists so osascript doesn't error
        if not os.path.isdir(start_dir):
            start_dir = str(Path.home())
        # Escape for the AppleScript string literal: an unescaped quote would
        # end the string and let the rest of the path evaluate as AppleScript.
        safe_start = start_dir.replace("\\", "\\\\").replace('"', '\\"')
        script = (
            f'POSIX path of (choose folder with prompt "Select output folder:" '
            f'default location POSIX file "{safe_start}")'
        )
        result = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            return result.stdout.strip()
        return None

    path = await asyncio.to_thread(_pick)
    return {"path": path}


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
async def index():
    return FileResponse(
        os.path.join(STATIC_DIR, "index.html"),
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
    )
