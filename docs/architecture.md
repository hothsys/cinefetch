# Architecture

CineFetch is a local web app: a Python/FastAPI backend that serves both the API and a static vanilla-JS frontend. No build step, no framework.

## Stack

- **Backend**: Python 3.10+, [FastAPI](https://fastapi.tiangolo.com/) + Uvicorn, on `localhost:8080` (`APP_PORT` in `app.conf`).
- **Frontend**: plain HTML / CSS / JS (`static/`), Josefin Sans font.
- **Imaging**: Pillow + pillow-heif (JPEG/PNG/HEIC/TIFF), rawpy/LibRaw (RAW), ffmpeg (video frames).
- **iOS access**: [pymobiledevice3](https://github.com/doronz88/pymobiledevice3) over usbmux/AFC.

## Backend modules (`app/`)

| Module | Responsibility |
|---|---|
| `main.py` | FastAPI app, all routes, SSE streams, static serving |
| `volumes.py` | Detect mounted volumes under `/Volumes/` and connected iOS devices |
| `scanner.py` | Recursively discover media files on a filesystem volume |
| `ios_device.py` | iPhone access over AFC: scan, read, stream, copy, deleted-photo detection |
| `afc_pool.py` | Pool of reusable AFC connections to the device |
| `thumbnails.py` | Per-format thumbnail generation + in-memory and on-disk caches |
| `importer.py` | Bulk copy pipeline: parallel copies, renaming, integrity verification |
| `models.py` | Pydantic models and the file-extension classification constants |
| `logger.py` | Async (non-blocking) logging to `cinefetch.log` |
| `paths.py` | Resolves the cache and log directories (beside the code, or `~/Library/` when installed) |
| `config.py` | Reads `app.conf`; every name-derived string comes from here |

## Frontend (`static/`)

- `index.html` defines the layout: header, year sidebar, thumbnail grid, import panel, lightbox.
- The logic is split by concern: `core.js` (shared state + utilities), `scan.js` (volume SSE, streamed scanning), `grid.js` (virtual-scroll grid, lazy thumbnails), `filters.js` (selection, filters, year sidebar), `import.js` (rename builder, import progress), `viewers.js` (lightbox, context menu, info modal), `main.js` (event wiring, init).
- `style.css` provides the dark theme.

## API endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/volumes` | List mounted volumes + iOS devices |
| GET | `/api/volumes/stream` | SSE: pushes volume changes as they connect/disconnect |
| GET | `/api/scan?volume=` | SSE: streams discovered files in batches |
| GET | `/api/trashed?volume=` | Authoritative deleted-photo set (iOS); prunes after scan |
| GET | `/api/subtypes?volume=` | Live Photo / Slow-motion / Timelapse labels (iOS) |
| GET | `/api/thumbnail?path=&size=` | JPEG thumbnail (generated on demand, cached) |
| GET | `/api/file?path=` | Raw file bytes (lightbox full-res image / video streaming) |
| GET | `/api/metadata?path=` | File info + EXIF/ffprobe fields for the Get Info panel |
| POST | `/api/reveal?path=` | Reveal a local file or folder in Finder |
| POST | `/api/stream-quicktime?path=` | Open a video in QuickTime Player as a stream from `/api/file` (macOS) |
| GET | `/api/stream-quicktime/available` | Whether QuickTime Player is installed; the menu greys the option out when not |
| POST | `/api/import` | Start a bulk copy job; returns a job id |
| GET | `/api/import/{job_id}/progress` | SSE: streams copy progress |
| POST | `/api/import/{job_id}/cancel` | Cancel a running import |
| POST | `/api/clear-cache` | Wipe the thumbnail cache (disk + memory) |
| GET | `/api/validate-path?path=` | Check an output directory is writable |
| GET | `/api/pick-directory` | Native macOS folder picker (via `osascript`) |
| GET | `/api/default-output-dir` | Returns `~/Pictures` |

## Request flow

```
Browser ──/api/volumes/stream──► detects iPhone / SD card
        ──/api/scan────────────► streams file metadata (newest year first)
        ──/api/trashed─────────► prunes deleted photos from the view
        ──/api/thumbnail───────► lazy, only for visible cells (+ idle warming)
        ──/api/import──────────► parallel byte-for-byte copy with progress
```

## Concurrency model

Everything is `asyncio`; blocking work (image decode, `shutil.copy2`) is offloaded with `asyncio.to_thread`. See [Caching](caching.md) and [Importing](importing.md) for the specific limits (connection pool size, parallel-copy count, thumbnail queue depth).

## Application identity

`app.conf` in the project root is the single source of truth for the app's
name. It's a flat `KEY="value"` file so the Python backend (`app/config.py`)
and the bash installers (`scripts/_config.sh`) can both read it:

```
APP_NAME="CineFetch"
APP_SLUG="cinefetch"
APP_PORT="8080"
```

Everything name-derived follows from those values: the log filename, cache
directory, logger namespace, `CINEFETCH_LOG_DIR` / `CINEFETCH_CACHE_DIR`
environment overrides, the FastAPI title, the macOS bundle (`/Applications/
CineFetch.app`, id `com.cinefetch.app`), the launchd label
(`com.cinefetch.server`), and the server URL. The `Info.plist` and launch-agent
plist are templates (`scripts/*.plist.in`) filled in at install time.

Both readers validate: a non-numeric or out-of-range `APP_PORT` fails at
startup with a message naming the file, rather than surfacing later as a
confusing bind error.

Two places stay hardcoded on purpose: the `<title>` and `<h1>` in
`static/index.html`, because the frontend is served as a static file with no
template step, and the prose in `README.md` and `docs/`. See
[Renaming the application](installation.md#renaming-the-application).

## Deployment

Run from a checkout with `python3 run.py`, or install it as a real Mac app that
starts at login: `/Applications/CineFetch.app` plus a `launchd` agent at
`/Library/LaunchAgents/com.cinefetch.server.plist`. See [Installation](installation.md).

## Privacy

100% local. Nothing leaves your Mac: no account, no telemetry, no network calls except to the connected device and the local filesystem.
