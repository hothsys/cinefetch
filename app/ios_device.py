import asyncio
import os
import re
from collections.abc import AsyncGenerator
from contextlib import suppress

from app import logger, paths
from app.models import ALL_EXTENSIONS, FileEntry, VolumeInfo, classify_file_type

log = logger.get("ios_device")

AFC_PREFIX = "afc://"


def is_afc_path(path: str) -> bool:
    return path.startswith(AFC_PREFIX)


# Real device ids are hex, sometimes with one dash group (e.g. the 40-character
# serial or the 25-character dashed form). Anything else - dots, slashes,
# backslashes, empty - is a crafted path, not a device. The length cap just
# keeps abuse bounded; the character set is what blocks traversal.
_UDID_PATTERN = re.compile(r"[A-Za-z0-9-]{1,64}")


def parse_afc_path(path: str) -> tuple[str, str]:
    rest = path[len(AFC_PREFIX) :]
    udid, _, device_path = rest.partition("/")
    if not _UDID_PATTERN.fullmatch(udid):
        raise ValueError(f"invalid AFC device id in path: {path!r}")
    return udid, "/" + device_path


def make_afc_path(udid: str, device_path: str) -> str:
    return f"{AFC_PREFIX}{udid}{device_path}"


async def _get_lockdown(serial: str):
    from pymobiledevice3.lockdown import create_using_usbmux

    return await create_using_usbmux(serial=serial)


async def list_ios_devices() -> list[VolumeInfo]:
    try:
        from pymobiledevice3.usbmux import list_devices

        devices = await asyncio.wait_for(list_devices(), 10)
    except Exception:
        return []

    volumes = []
    for d in devices:
        try:
            lockdown = await asyncio.wait_for(_get_lockdown(d.serial), 10)
            name = lockdown.display_name or d.serial
            volumes.append(
                VolumeInfo(
                    name=f"{name} (iOS)",
                    path=make_afc_path(d.serial, "/DCIM"),
                    size_bytes=None,
                    free_bytes=None,
                )
            )
        except Exception:
            continue
    return volumes


async def _scan_folder(
    udid: str, folder_path: str, trashed: set[str], skipped: dict[str, int]
) -> list[FileEntry]:
    from app.afc_pool import pooled_afc

    entries = []
    async with pooled_afc(udid, f"scan {folder_path}") as afc:
        try:
            files = await afc.listdir(folder_path + "/")
        except Exception:
            skipped["folders"] += 1
            return entries

        for filename in files:
            if filename.startswith("."):
                continue
            # Match trashed by directory + basename (no extension) so a deleted
            # Live Photo excludes both its still (.JPG/.HEIC) and paired .MOV.
            stem = os.path.splitext(filename)[0]
            if f"{folder_path}/{stem}" in trashed:
                continue
            ext = os.path.splitext(filename)[1].lower()
            if ext not in ALL_EXTENSIONS:
                continue
            file_type = classify_file_type(ext)
            if file_type is None:
                continue

            file_path = f"{folder_path}/{filename}"
            try:
                info = await afc.stat(file_path)
                size = info.get("st_size", 0)
                mtime = info.get("st_mtime")
                mtime_ts = mtime.timestamp() if mtime else 0
            except Exception:
                size = 0
                mtime_ts = 0

            entries.append(
                FileEntry(
                    path=make_afc_path(udid, file_path),
                    filename=filename,
                    extension=ext,
                    size_bytes=size,
                    modified_time=mtime_ts,
                    file_type=file_type,
                )
            )
    return entries


# Cache of trashed (device-relative) paths per device. The iOS Photos.sqlite is
# ~500MB, so we only re-download it when it has actually changed, detected via a
# cheap signature (size+mtime of the DB and its write-ahead log). Persisted to
# disk so the filter survives restarts. Deleting photos on the phone changes the
# DB, which bumps the signature and triggers a refresh.
_trashed_cache: dict[str, set[str]] = {}
_subtype_cache: dict[str, dict[str, str]] = {}
_trashed_sig: dict[str, str] = {}
_trashed_locks: dict[str, asyncio.Lock] = {}
_CACHE_DIR = paths.cache_dir()


def _trashed_cache_path(udid: str) -> str:
    return os.path.join(_CACHE_DIR, f"trashed_{udid}.json")


# Bump when the cached format changes, to invalidate stale caches.
# v2: paths are directory + basename (no extension) to cover Live Photo .MOVs.
# v3: also caches media subtypes (live/slowmo/timelapse) from the same DB read.
_TRASHED_CACHE_VERSION = 3


def _load_trashed_from_disk(udid: str) -> tuple[set[str], dict[str, str], str] | None:
    import json

    try:
        with open(_trashed_cache_path(udid)) as f:
            data = json.load(f)
        if data.get("v") != _TRASHED_CACHE_VERSION:
            return None  # old format, force a rebuild
        return set(data.get("paths", [])), data.get("subtypes", {}), data.get("sig", "")
    except Exception:
        return None


async def _db_signature(udid: str) -> str:
    """Cheap change-detection for Photos.sqlite: size+mtime of the DB and its
    WAL. Changes whenever photos are added, deleted, or trashed."""
    from app.afc_pool import pooled_afc

    parts = []
    try:
        async with pooled_afc(udid, "photo-db signature") as afc:
            for p in ("/PhotoData/Photos.sqlite", "/PhotoData/Photos.sqlite-wal"):
                try:
                    info = await afc.stat(p)
                    mt = info.get("st_mtime")
                    parts.append(f"{info.get('st_size', 0)}:{mt.timestamp() if mt else 0}")
                except Exception:
                    parts.append("0")
    except Exception:
        return ""
    return "|".join(parts)


async def get_trashed_set(udid: str) -> set[str]:
    """Return the current set of trashed device paths, re-downloading the Photos
    DB only if its signature changed since we last cached it. Also refreshes
    the media-subtype cache (see get_subtype_map) from the same DB read."""
    lock = _trashed_locks.setdefault(udid, asyncio.Lock())
    async with lock:
        sig = await _db_signature(udid)

        # In-memory cache still valid?
        if udid in _trashed_cache and _trashed_sig.get(udid) == sig and sig:
            return _trashed_cache[udid]

        # Disk cache still valid?
        if udid not in _trashed_cache:
            disk = _load_trashed_from_disk(udid)
            if disk is not None:
                _trashed_cache[udid], _subtype_cache[udid], _trashed_sig[udid] = disk
        if _trashed_sig.get(udid) == sig and sig:
            return _trashed_cache[udid]

        # Stale or missing, so re-download and re-query.
        trashed, subtypes = await _query_photo_db(udid)
        _trashed_cache[udid] = trashed
        _subtype_cache[udid] = subtypes
        _trashed_sig[udid] = sig
        _persist_trashed(udid, trashed, subtypes, sig)
        return trashed


async def get_subtype_map(udid: str) -> dict[str, str]:
    """Return {directory + basename (no ext): 'live'|'slowmo'|'timelapse'} for
    the device's current photo library. Piggybacks on get_trashed_set's
    refresh so Photos.sqlite is downloaded once per change, not once per
    feature that needs it."""
    # Badges are optional: keep the last known labels if the refresh fails
    with suppress(Exception):
        await get_trashed_set(udid)
    return _subtype_cache.get(udid, {})


_PHOTO_DB = "/PhotoData/Photos.sqlite"

# Hard caps on phone reads. A hung read used to hold its pooled connection and
# its thumbnail semaphore slot forever, wedging the thumbnail queue (#83).
# File reads get a generous cap (a full ProRAW pull is seconds over USB); the
# WAL copy gets a short one, since it runs right after a scan, often while the
# phone is still writing it.
AFC_READ_TIMEOUT = 60
PHOTO_DB_TIMEOUT = 60
PHOTO_WAL_TIMEOUT = 15
# Closing a file handle is best-effort cleanup: a wedged phone must not hang
# it, or the pooled connection leaks even when the read itself timed out (#90).
AFC_CLOSE_TIMEOUT = 5
# A stream whose consumer stops taking chunks (paused video, closed lightbox,
# background tab) holds its pooled connection while parked between chunks,
# where no read timeout applies, and the stalled send buffer keeps the server
# from noticing the client went away (#94). The stream producer releases the
# connection when the consumer has not taken a chunk for this long; a browser
# that still wants the video sends a fresh Range request, which is normal
# media behavior.
STREAM_IDLE_TIMEOUT = 5
# 4 MB reads with 3 in flight (12 MB per stream): 1 MB reads made throughput
# latency-bound, one USB round trip per MB, well under the ~40 MB/s link
# (#113). Each read is still capped by the range the player asked for, so
# small probes and the moov read cost no extra bytes. The importer's copy
# path already reads in 8 MB chunks without trouble.
STREAM_CHUNK_SIZE = 4 * 1024 * 1024
STREAM_BUFFER_CHUNKS = 3
# Cap concurrent video streams so scrubbing or a seek storm cannot fill every
# pool slot and starve thumbnails and other short reads (#96). One playing
# video needs 1-3 slots; beyond the cap, extra stream requests queue here
# instead of inside the pool.
VIDEO_STREAM_LIMIT = 4
_video_stream_slots = asyncio.Semaphore(VIDEO_STREAM_LIMIT)

# Playback wins the cable: while a phone file streams, grid thumbnail
# generation waits instead of sharing the ~40 MB/s USB link (#111).
_active_streams = 0
_streams_idle = asyncio.Event()
_streams_idle.set()


def _stream_opened() -> None:
    global _active_streams
    _active_streams += 1
    _streams_idle.clear()


def _stream_closed() -> None:
    global _active_streams
    _active_streams = max(0, _active_streams - 1)
    if _active_streams == 0:
        _streams_idle.set()


async def wait_for_idle_streams() -> None:
    """Return once no phone file is streaming (at once when none is)."""
    await _streams_idle.wait()


async def _phone_read(coro, timeout: float, what: str):
    """Bound a phone read and make a wedged phone loud in the log (#96)."""
    try:
        return await asyncio.wait_for(coro, timeout)
    except asyncio.TimeoutError:
        log.warning("Phone read timed out after %ss: %s", timeout, what)
        raise


async def _fclose_best_effort(afc, handle) -> None:
    """Close an AFC file handle, never hanging or raising (#90)."""
    with suppress(Exception):
        await asyncio.wait_for(afc.fclose(handle), AFC_CLOSE_TIMEOUT)


async def _download_photo_db(afc, dest_dir: str, with_wal: bool = True) -> str:
    """Copy Photos.sqlite and, when the phone has one, its write-ahead log into
    dest_dir, and return the DB path.

    iOS keeps the DB in WAL mode, so a photo trashed moments ago lives only in
    the -wal file until the next checkpoint. SQLite replays the log on open when
    it sits next to the DB. The -shm index is not copied: SQLite rebuilds it
    from the log, and a copy taken while the phone is writing can be stale.
    A missing or unreadable log is skipped, which gives the checkpointed view.
    Both copies are time-boxed (#83): a timeout propagates so the pooled
    connection is discarded, since a cancelled transfer leaves it unusable.
    """
    db_path = os.path.join(dest_dir, "Photos.sqlite")
    with open(db_path, "wb") as f:
        f.write(
            await _phone_read(afc.get_file_contents(_PHOTO_DB), PHOTO_DB_TIMEOUT, "photo database")
        )
    wal = b""
    if with_wal:
        try:
            wal = await _phone_read(
                afc.get_file_contents(_PHOTO_DB + "-wal"), PHOTO_WAL_TIMEOUT, "photo database WAL"
            )
        except asyncio.TimeoutError:
            raise
        except Exception:
            wal = b""
    if wal:
        with open(db_path + "-wal", "wb") as f:
            f.write(wal)
    return db_path


def _read_photo_db(db_path: str) -> tuple[set[str], dict[str, str]]:
    """Trashed paths and media subtypes from a local copy of Photos.sqlite."""
    import sqlite3

    conn = sqlite3.connect(db_path)
    try:
        trashed_rows = conn.execute(
            "SELECT ZDIRECTORY, ZFILENAME FROM ZASSET WHERE ZTRASHEDSTATE != 0"
        ).fetchall()
        # ZKINDSUBTYPE: 2 = Live Photo (on the still), 101 = Slow-motion,
        # 102 = Timelapse (both on the video), verified against real ZASSET
        # rows on a live device, cross-checked with each format's actual
        # frame rate and the Live Photo's shared content-identifier UUID.
        subtype_rows = conn.execute(
            "SELECT ZDIRECTORY, ZFILENAME, ZKINDSUBTYPE FROM ZASSET "
            "WHERE (ZKIND = 0 AND ZKINDSUBTYPE = 2) "
            "OR (ZKIND = 1 AND ZKINDSUBTYPE IN (101, 102))"
        ).fetchall()
    finally:
        conn.close()
    # Key by directory + basename (drop extension) so a Live Photo's still
    # and paired .MOV both resolve to the same entry.
    trashed = {f"/{d}/{os.path.splitext(f)[0]}" for d, f in trashed_rows if d and f}
    labels = {2: "live", 101: "slowmo", 102: "timelapse"}
    subtypes = {
        f"/{d}/{os.path.splitext(f)[0]}": labels[subtype]
        for d, f, subtype in subtype_rows
        if d and f
    }
    return trashed, subtypes


async def _query_photo_db(udid: str) -> tuple[set[str], dict[str, str]]:
    """Raises when the check could not be made, so a failure is never cached
    or mistaken for "nothing was deleted"."""
    import tempfile

    from app.afc_pool import pooled_afc

    with tempfile.TemporaryDirectory() as tmp_dir:
        try:
            async with pooled_afc(udid, "photo-db download") as afc:
                db_path = await _download_photo_db(afc, tmp_dir)
        except asyncio.TimeoutError:
            # A hung copy wedged its connection (pooled_afc discarded it).
            # Retry once without the WAL on a fresh connection: the
            # checkpointed view beats none, and the next scan tries the
            # WAL again.
            async with pooled_afc(udid, "photo-db download") as afc:
                db_path = await _download_photo_db(afc, tmp_dir, with_wal=False)
        return _read_photo_db(db_path)


def _persist_trashed(udid: str, paths: set[str], subtypes: dict[str, str], sig: str) -> None:
    import json

    try:
        os.makedirs(_CACHE_DIR, exist_ok=True)
        with open(_trashed_cache_path(udid), "w") as f:
            json.dump(
                {
                    "v": _TRASHED_CACHE_VERSION,
                    "sig": sig,
                    "paths": sorted(paths),
                    "subtypes": subtypes,
                },
                f,
            )
    except Exception:
        pass


async def scan_ios_device(
    udid: str, skipped: dict[str, int] | None = None
) -> AsyncGenerator[list[FileEntry], None]:
    from app.afc_pool import pooled_afc

    skipped = {"folders": 0, "files": 0} if skipped is None else skipped

    # Filter with whatever trashed set is already cached (fast, no download).
    # The frontend prunes any newly-deleted files afterward via /api/trashed.
    if udid not in _trashed_cache:
        disk = _load_trashed_from_disk(udid)
        if disk is not None:
            _trashed_cache[udid], _subtype_cache[udid], _trashed_sig[udid] = disk
    trashed = _trashed_cache.get(udid, set())

    async with pooled_afc(udid, "scan") as afc:
        try:
            folders = await afc.listdir("/DCIM/")
        except Exception:
            skipped["folders"] += 1
            return

    # Newest folders first (DCIM folders are sequentially numbered)
    subfolders = [
        f"/DCIM/{f}"
        for f in sorted(folders, reverse=True)
        if not f.startswith(".") and f.endswith("APPLE")
    ]

    sem = asyncio.Semaphore(6)

    async def scan_with_sem(folder):
        async with sem:
            return await _scan_folder(udid, folder, trashed, skipped)

    # Launch all concurrently but await in folder order so results stream
    # newest-first without waiting for the entire device to be scanned.
    tasks = [asyncio.create_task(scan_with_sem(f)) for f in subfolders]

    batch_size = 50
    for task in tasks:
        entries = await task
        entries.sort(key=lambda f: f.filename, reverse=True)
        for i in range(0, len(entries), batch_size):
            yield entries[i : i + batch_size]


async def get_ios_file(path: str, max_bytes: int | None = None) -> bytes:
    from app.afc_pool import pooled_afc

    udid, device_path = parse_afc_path(path)
    async with pooled_afc(udid, f"read {path}") as afc:

        async def _read():
            if max_bytes:
                handle = await afc.fopen(device_path)
                try:
                    return await afc.fread(handle, max_bytes)
                finally:
                    await _fclose_best_effort(afc, handle)
            return await afc.get_file_contents(device_path)

        # Bounded wait: a timeout exits the pooled block with an exception,
        # which discards the wedged connection instead of pooling it.
        return await _phone_read(_read(), AFC_READ_TIMEOUT, path)


async def _afc_seek(afc, handle: int, offset: int) -> bool:
    """Seek an open AFC handle to an absolute offset (whence=SET). Uses the
    FILE_SEEK opcode directly since pymobiledevice3 doesn't expose it."""
    import struct

    from pymobiledevice3.services.afc import AfcOpcode

    try:
        req = struct.pack("<QQq", handle, 0, offset)
        status, _ = await afc._send_and_wait(AfcOpcode.FILE_SEEK, req)
        return status == 0
    except Exception:
        return False


async def get_ios_ranges(path: str, ranges: list[tuple[int, int]]) -> list[bytes]:
    """Read arbitrary (offset, length) ranges of a file in one AFC session.
    Seeks to each range; when the handle cannot seek, reads and discards
    forward to it (a backward seek failure raises). Ranges are read in
    ascending offset order."""
    from app.afc_pool import pooled_afc

    udid, device_path = parse_afc_path(path)
    ordered = sorted(ranges)
    async with pooled_afc(udid, f"read {path}") as afc:

        async def _read():
            handle = await afc.fopen(device_path)
            try:
                out = []
                pos = 0
                for offset, length in ordered:
                    if offset != pos:
                        if await _afc_seek(afc, handle, offset):
                            pos = offset
                        else:
                            if offset < pos:
                                raise OSError(f"seek to {offset} failed for {path}")
                            while pos < offset:
                                chunk = await afc.fread(handle, min(4 * 1024 * 1024, offset - pos))
                                if not chunk:
                                    raise OSError(f"file ended at {pos}, need {offset}")
                                pos += len(chunk)
                    data = await afc.fread(handle, length)
                    out.append(data)
                    pos = offset + len(data)
                return out
            finally:
                await _fclose_best_effort(afc, handle)

        return await _phone_read(_read(), AFC_READ_TIMEOUT, path)


async def get_ios_head_tail(path: str, head_bytes: int, tail_bytes: int) -> tuple[bytes, bytes]:
    """Read the first head_bytes and last tail_bytes of a file. iPhone MOVs
    store the moov atom at the end, so we need both the frame data (head) and
    the moov index (tail) to extract a thumbnail without downloading it all."""
    from app.afc_pool import pooled_afc

    udid, device_path = parse_afc_path(path)
    async with pooled_afc(udid, f"read {path}") as afc:
        return await _phone_read(
            _read_head_tail(afc, device_path, head_bytes, tail_bytes), AFC_READ_TIMEOUT, path
        )


async def _read_head_tail(
    afc, device_path: str, head_bytes: int, tail_bytes: int
) -> tuple[bytes, bytes]:
    info = await afc.stat(device_path)
    size = info.get("st_size", 0)
    handle = await afc.fopen(device_path)
    try:
        head = await afc.fread(handle, head_bytes)
        tail = b""
        if size > head_bytes:
            start = max(size - tail_bytes, len(head))
            if await _afc_seek(afc, handle, start):
                tail = await afc.fread(handle, size - start)
            else:
                # Fallback: read-and-discard to the tail (no seek support)
                pos = len(head)
                while pos < start:
                    chunk = await afc.fread(handle, min(4 * 1024 * 1024, start - pos))
                    if not chunk:
                        break
                    pos += len(chunk)
                while True:
                    chunk = await afc.fread(handle, 4 * 1024 * 1024)
                    if not chunk:
                        break
                    tail += chunk
        return head, tail
    finally:
        await _fclose_best_effort(afc, handle)


async def stream_ios_file(
    path: str, start: int = 0, end: int | None = None, chunk_size: int = STREAM_CHUNK_SIZE
):
    """Stream a device file, or the inclusive byte span start..end of it.

    A producer task owns the pooled connection and hands chunks over through a
    small buffer. If the consumer stops taking chunks for STREAM_IDLE_TIMEOUT
    (paused or abandoned playback), the producer releases the connection and
    ends the stream instead of holding the slot forever (#94).
    """
    from app.afc_pool import pooled_afc

    udid, device_path = parse_afc_path(path)
    queue: asyncio.Queue = asyncio.Queue(maxsize=STREAM_BUFFER_CHUNKS)
    done = object()

    async def produce() -> None:
        item = done
        try:
            async with _video_stream_slots, pooled_afc(udid, f"stream {path}") as afc:
                info = await _phone_read(afc.stat(device_path), AFC_READ_TIMEOUT, f"stream {path}")
                file_size = info.get("st_size", 0)
                last = file_size - 1 if end is None else min(end, file_size - 1)
                handle = await _phone_read(
                    afc.fopen(device_path), AFC_READ_TIMEOUT, f"stream {path}"
                )
                try:
                    if start > 0 and not await _phone_read(
                        _afc_seek(afc, handle, start), AFC_READ_TIMEOUT, f"stream {path}"
                    ):
                        # No seek support: read and discard up to the start.
                        skipped = 0
                        while skipped < start:
                            chunk = await _phone_read(
                                afc.fread(handle, min(4 * 1024 * 1024, start - skipped)),
                                AFC_READ_TIMEOUT,
                                f"stream {path}",
                            )
                            if not chunk:
                                return
                            skipped += len(chunk)
                    remaining = last - start + 1
                    while remaining > 0:
                        to_read = min(chunk_size, remaining)
                        chunk = await _phone_read(
                            afc.fread(handle, to_read), AFC_READ_TIMEOUT, f"stream {path}"
                        )
                        if not chunk:
                            break
                        remaining -= len(chunk)
                        try:
                            await asyncio.wait_for(queue.put(chunk), STREAM_IDLE_TIMEOUT)
                        except asyncio.TimeoutError:
                            log.warning(
                                "Stream idle >%ds, releasing phone connection: %s",
                                STREAM_IDLE_TIMEOUT,
                                path,
                            )
                            return
                finally:
                    await _fclose_best_effort(afc, handle)
        except Exception as exc:
            # Deliver the failure to the consumer so it sees the same error a
            # direct read would have raised.
            item = exc
        finally:
            # The slot is already released by now, so this put must not hang
            # the producer when the consumer has gone away.
            with suppress(BaseException):
                await asyncio.wait_for(queue.put(item), STREAM_IDLE_TIMEOUT)

    producer = asyncio.create_task(produce())
    _stream_opened()
    try:
        while True:
            item = await queue.get()
            if item is done:
                return
            if isinstance(item, BaseException):
                raise item
            yield item
    finally:
        _stream_closed()
        if not producer.done():
            producer.cancel()
        with suppress(BaseException):
            await producer


async def get_ios_file_size(path: str) -> int:
    from app.afc_pool import pooled_afc

    udid, device_path = parse_afc_path(path)
    async with pooled_afc(udid, f"stat {path}") as afc:
        info = await _phone_read(afc.stat(device_path), AFC_READ_TIMEOUT, path)
        return info.get("st_size", 0)


async def copy_ios_file(path: str, dest: str):
    """Copy a file off the device to a local path over a single pooled AFC
    connection, in 8 MB chunks, and verify the byte count matches the source."""
    import aiofiles

    from app.afc_pool import pooled_afc

    udid, device_path = parse_afc_path(path)
    async with pooled_afc(udid, f"copy {path}") as afc:
        info = await afc.stat(device_path)
        expected = info.get("st_size", 0)
        handle = await afc.fopen(device_path)
        written = 0
        try:
            async with aiofiles.open(dest, "wb") as out:
                while True:
                    chunk = await afc.fread(handle, 8 * 1024 * 1024)
                    if not chunk:
                        break
                    await out.write(chunk)
                    written += len(chunk)
        finally:
            await _fclose_best_effort(afc, handle)
    if expected and written != expected:
        raise OSError(f"incomplete copy: {written} of {expected} bytes")
