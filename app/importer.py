import asyncio
import errno
import fcntl
import hashlib
import os
import re
import shutil
import unicodedata
import uuid
from contextlib import contextmanager, suppress
from datetime import datetime

from app import logger
from app.ios_device import is_afc_path
from app.models import ImportProgress, ImportRequest

log = logger.get("importer")

try:
    from PIL import Image
except ImportError:
    Image = None

PARALLEL_COPIES = 6
# Edit and metadata files that sit beside a photo or video: .AAE holds iOS
# edits (crops, filters, the slow-motion section), .THM a thumbnail, .XMP
# metadata. They travel with their media so an import is complete.
SIDECAR_EXTENSIONS = {".aae", ".thm", ".xmp"}


def _extract_date(file_path: str) -> str | None:
    if Image is None:
        return None
    try:
        img = Image.open(file_path)
        exif = img.getexif()
        date_str = exif.get(36867) or exif.get(306)
        if date_str:
            return date_str.strip()
    except Exception:
        pass
    return None


def compute_filename(
    source_path: str,
    pattern: str | None,
    prefix: str | None,
    date_format: str | None,
    counter: int,
    counter_padding: int,
    date_override: datetime | None = None,
) -> str:
    original = os.path.splitext(os.path.basename(source_path))[0]
    ext = os.path.splitext(source_path)[1]

    if not pattern:
        base = os.path.basename(source_path)
        return base if base not in ("", ".", "..") else "_"

    needs_date = "{date}" in pattern or "{datetime}" in pattern

    dt = date_override
    # Only read EXIF (a full image open) when the pattern actually needs a date.
    if needs_date and dt is None and not is_afc_path(source_path):
        date_taken = _extract_date(source_path)
        if date_taken:
            for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
                try:
                    dt = datetime.strptime(date_taken, fmt)
                    break
                except ValueError:
                    continue
        if dt is None:
            try:
                dt = datetime.fromtimestamp(os.path.getmtime(source_path))
            except OSError:
                dt = datetime.now()
    elif needs_date and dt is None:
        dt = datetime.now()

    dfmt = date_format or "%Y%m%d"
    replacements = {
        "{original}": original,
        "{ext}": ext,
        "{date}": dt.strftime(dfmt) if dt else "",
        "{datetime}": dt.strftime("%Y%m%d_%H%M%S") if dt else "",
        "{counter}": str(counter).zfill(counter_padding),
        "{prefix}": prefix or "",
    }

    name = pattern
    for key, val in replacements.items():
        name = name.replace(key, val)

    # Flatten path separators so a crafted pattern or prefix can never write
    # outside the output folder; the result is always a plain filename.
    name = name.replace("/", "_").replace("\\", "_")
    if name in ("", ".", ".."):
        name = "_"

    return name + ext


def _resolve_collision(
    output_dir: str,
    filename: str,
    reserved: set,
    companion_exts: tuple[str, ...] = (),
) -> str:
    # A name is taken if it's already on disk OR already claimed by another
    # in-flight copy this run. The `reserved` set closes the race where two
    # parallel tasks would otherwise pick the same name and overwrite each other.
    # The media name and its companion (sidecar) names are one unit: a stem
    # only counts as free when the media name and every companion name on
    # that stem are free, so an existing orphan sidecar (no matching media)
    # or a second media file sharing the stem moves the whole pair to the
    # next suffix instead of overwriting or splitting it.
    # Look up only a single child in the chosen directory. A dangling symlink
    # still occupies the name, but neither it nor leaf components are followed.
    try:
        directory = os.open(output_dir, os.O_RDONLY | os.O_DIRECTORY)
    except FileNotFoundError:
        directory = None

    def taken(name: str) -> bool:
        leaf = os.path.basename(name)
        if not leaf or leaf != name or leaf in (".", ".."):
            raise ValueError("import name must be a single filename")
        if leaf in reserved:
            return True
        if directory is None:
            return False
        try:
            os.stat(leaf, dir_fd=directory, follow_symlinks=False)
        except FileNotFoundError:
            return False
        return True

    try:
        base, ext = os.path.splitext(filename)
        stem = base
        suffix = 0
        while taken(stem + ext) or any(taken(stem + cext) for cext in companion_exts):
            suffix += 1
            stem = f"{base}_{suffix}"
        return stem + ext
    finally:
        if directory is not None:
            os.close(directory)


# Filesystems without flock (some network shares) answer with one of these
_NO_FLOCK = {errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOLCK, errno.ENOSYS}


@contextmanager
def _claim(path: str):
    """Hold a claim file, yielding False if someone else holds it. The lock goes
    away with the process, so a stopped import never keeps a name taken."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    held = False
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            # The holder removes the file on release; a lock on a removed
            # file claims nothing.
            held = os.path.samestat(os.fstat(fd), os.stat(path))
        except (BlockingIOError, FileNotFoundError):
            pass
        except OSError as error:
            if error.errno not in _NO_FLOCK:
                raise
            # No locks here: an exclusive directory still separates live jobs
            try:
                os.mkdir(path + ".dir")
            except FileExistsError:
                pass
            else:
                try:
                    yield True
                finally:
                    # A failed cleanup must not turn a finished copy into an error
                    for remove, leftover in ((os.rmdir, path + ".dir"), (os.remove, path)):
                        try:
                            remove(leftover)
                        except OSError as error:
                            log.warning(
                                "Could not release import name reservation: %s", _reason(error)
                            )
                return
        yield held
    finally:
        if held:
            try:
                os.remove(path)
            except OSError as error:
                log.warning("Could not release import name reservation: %s", _reason(error))
        os.close(fd)


@contextmanager
def _reserve_import_name(output_dir: str, filename: str, companion_exts: tuple[str, ...]):
    """Claim one stem across jobs and processes until its copy finishes."""
    busy = set()
    while True:
        candidate = _resolve_collision(output_dir, filename, busy, companion_exts)
        stem = os.path.splitext(candidate)[0]
        # Treat case and Unicode aliases as the same claim, even on disks
        # that normalize names. Hashing also keeps long names within limits.
        key = unicodedata.normalize("NFC", stem.casefold())
        digest = hashlib.sha256(os.fsencode(key)).hexdigest()
        claim = os.path.join(output_dir, f".cinefetch-claim-{digest}")
        with _claim(claim) as held:
            # Another job can complete and release its claim between name
            # selection and locking. Check the destination again under the claim.
            if held and (
                _resolve_collision(output_dir, candidate, set(), companion_exts) == candidate
            ):
                yield candidate
                return
            busy.add(candidate)


async def _afc_file_datetime(path: str) -> datetime | None:
    """Capture date for an iPhone file: the DCIM file's own timestamp, which the
    camera sets when the photo is saved. Reading EXIF would mean downloading
    every renamed file's header over AFC; the file date is free. None on any
    error, so the rename falls back to the import date as before."""
    from app.afc_pool import pooled_afc
    from app.ios_device import parse_afc_path

    try:
        udid, device_path = parse_afc_path(path)
        async with pooled_afc(udid) as afc:
            info = await afc.stat(device_path)
        return info.get("st_mtime") or None
    except Exception:
        return None


def _destination(output_dir: str, filename: str) -> str:
    """Join an import name onto the output folder and prove the result is a
    direct child of it. Filenames reach here already flattened by
    compute_filename; this is the hard backstop so a regression there (or a
    crafted sidecar extension) fails the file instead of writing outside the
    chosen folder. Raises ValueError on escape."""
    dest = os.path.join(output_dir, filename)
    root = os.path.realpath(output_dir)
    if os.path.dirname(os.path.realpath(dest)) != root:
        raise ValueError(f"import destination escapes the output folder: {filename!r}")
    return dest


async def _copy_one(source: str, dest: str) -> str | None:
    from app.ios_device import copy_ios_file, is_afc_path

    try:
        if is_afc_path(source):
            await copy_ios_file(source, dest)  # verifies size, raises on mismatch
        else:
            await asyncio.to_thread(shutil.copy2, source, dest)
            if os.path.getsize(source) != os.path.getsize(dest):
                raise OSError("size mismatch after copy")
    except Exception as e:
        # Never leave a partial/corrupt file behind.
        try:
            if os.path.exists(dest):
                os.remove(dest)
        except OSError:
            pass
        return _reason(e)
    return None


def _publish(partial: str, final: str):
    """Give a finished copy its name without ever replacing another file."""
    taken = "a file with this name appeared during the copy"
    try:
        os.link(partial, final)  # fails if the name exists; partial is removed after
    except FileExistsError:
        raise FileExistsError(errno.EEXIST, taken) from None
    except OSError:
        # No hard links on this disk (exFAT cards, some shares): check, then rename
        if os.path.lexists(final):
            raise FileExistsError(errno.EEXIST, taken) from None
        os.rename(partial, final)


async def _copy_complete(source: str, dest: str) -> str | None:
    """Copy to a hidden temporary name beside dest and rename once complete, so
    a file under its final name is never half written, even if the app stops."""
    partial = None
    try:
        # Both names must be direct children of the destination folder
        root = os.path.join(os.path.realpath(os.path.dirname(dest)), "")
        final = os.path.normpath(os.path.join(root, os.path.basename(dest)))
        temp = os.path.normpath(os.path.join(root, f".cinefetch-partial-{uuid.uuid4().hex}.tmp"))
        if not final.startswith(root) or not temp.startswith(root):
            raise ValueError("import destination escapes the output folder")
        partial = temp
        error = await _copy_one(source, partial)
        if error:
            return error
        _publish(partial, final)
    except Exception as e:
        return _reason(e)
    finally:
        # Gone already after a successful rename; also covers cancellation
        if partial is not None:
            with suppress(OSError):
                os.remove(partial)
    return None


def _reason(error: Exception) -> str:
    # Short reason from the error itself, never the raw exception string:
    # that embeds full filesystem paths, including folders with spaces or
    # backslash separators that no path regex reliably strips.
    if isinstance(error, OSError) and error.strerror:
        return error.strerror
    message = str(error)
    if message and "/" not in message and "\\" not in message:
        return message[:200]
    return type(error).__name__


def _entry(path: str, reason: str, kind: str) -> dict:
    # File name and a short reason only, so full filesystem paths never
    # reach the summary. Split on both separators: a Windows-style path
    # has no "/" for os.path.basename to split on here.
    name = re.split(r"[/\\]", path.rstrip("/\\"))[-1] if path else ""
    return {"file": name, "error": reason[:200], "kind": kind}


async def _find_sidecars(source: str) -> list[str]:
    """Sidecar files beside a source file. An edited iPhone photo (IMG_E1234)
    keeps its edit recipe under the original number (IMG_1234.AAE)."""
    from app.ios_device import parse_afc_path

    folder, name = source.rsplit("/", 1)
    stem = os.path.splitext(name)[0]
    stems = {stem}
    if stem.startswith("IMG_E"):
        stems.add("IMG_" + stem[len("IMG_E") :])

    if is_afc_path(source):
        from app.afc_pool import pooled_afc

        udid, device_path = parse_afc_path(source)
        device_folder = os.path.dirname(device_path)
        async with pooled_afc(udid, f"sidecars {source}") as afc:
            names = await afc.listdir(device_folder + "/")
    else:
        names = await asyncio.to_thread(os.listdir, folder)

    found = {}
    for n in sorted(names):
        base, ext = os.path.splitext(n)
        if base in stems and ext.lower() in SIDECAR_EXTENSIONS:
            found.setdefault(ext.lower(), f"{folder}/{n}")
    return list(found.values())


async def import_files(
    request: ImportRequest,
    progress_queue: asyncio.Queue,
    cancel_event: asyncio.Event,
) -> ImportProgress:
    os.makedirs(request.output_dir, exist_ok=True)
    progress = ImportProgress(total=len(request.files), completed=0)
    sem = asyncio.Semaphore(PARALLEL_COPIES)
    completed = 0
    succeeded = 0
    errors = []
    lock = asyncio.Lock()

    async def copy_task(i: int, source: str):
        nonlocal completed, succeeded
        if cancel_event.is_set():
            return

        date_override = None
        if (
            request.rename_pattern
            and ("{date}" in request.rename_pattern or "{datetime}" in request.rename_pattern)
            and is_afc_path(source)
        ):
            date_override = await _afc_file_datetime(source)

        filename = compute_filename(
            source,
            request.rename_pattern,
            request.prefix,
            request.date_format,
            request.counter_start + i,
            request.counter_padding,
            date_override=date_override,
        )

        # Find companions before reserving a name, so the media and sidecar
        # names are reserved as one unit below. A lookup failure does not
        # block the media import; it is reported as a companion warning
        # after a successful media copy, as before.
        sidecars: list[str] = []
        sidecar_lookup_error = None
        # Gated by the same semaphore as the copies: an ungated lookup per
        # file would queue a folder listing (or AFC connection) for every
        # selected file up front on a large import.
        async with sem:
            try:
                # One destination per companion extension, and never the
                # media file itself (importing a lone .XMP would otherwise
                # pair it with itself). _find_sidecars already dedupes by
                # extension; this keeps the unit reservation safe if that
                # ever changes.
                seen_exts = set()
                for side in await _find_sidecars(source):
                    side_ext = os.path.splitext(side)[1]
                    if side == source or side_ext.lower() in seen_exts:
                        continue
                    seen_exts.add(side_ext.lower())
                    sidecars.append(side)
            except Exception as e:
                sidecar_lookup_error = e

        companion_exts = tuple(os.path.splitext(side)[1] for side in sidecars)

        try:
            with _reserve_import_name(request.output_dir, filename, companion_exts) as filename:
                stem = os.path.splitext(filename)[0]
                dest = _destination(request.output_dir, filename)
                async with sem:
                    if cancel_event.is_set():
                        return
                    err = await _copy_complete(source, dest)

                if not err and not cancel_event.is_set():
                    if sidecar_lookup_error is not None:
                        errors.append(
                            _entry(
                                source,
                                f"sidecar lookup failed: {_reason(sidecar_lookup_error)}",
                                "companion",
                            )
                        )
                    async with sem:
                        for side, side_ext in zip(sidecars, companion_exts, strict=True):
                            try:
                                side_dest = _destination(request.output_dir, stem + side_ext)
                            except ValueError as e:
                                side_err = str(e)
                            else:
                                side_err = await _copy_complete(side, side_dest)
                            if side_err:
                                errors.append(_entry(side, side_err, "companion"))
        except (OSError, ValueError) as e:
            err = _reason(e)

        async with lock:
            completed += 1
            if err:
                errors.append(_entry(source, err, "media"))
            else:
                succeeded += 1
            progress.completed = completed
            progress.succeeded = succeeded
            progress.current_file = filename
            progress.errors = list(errors)
            await progress_queue.put(progress.model_copy())

    tasks = [asyncio.create_task(copy_task(i, src)) for i, src in enumerate(request.files)]
    await asyncio.gather(*tasks)

    if cancel_event.is_set():
        progress.status = "cancelled"
    elif any(e["kind"] == "media" for e in errors):
        progress.status = "completed_with_errors"
    elif errors:
        progress.status = "completed_with_warnings"
    else:
        progress.status = "completed"
    progress.completed = completed
    progress.succeeded = succeeded
    progress.errors = errors
    log.info(
        "Import %s: %d/%d files, %d errors",
        progress.status,
        completed,
        len(request.files),
        len(errors),
    )
    await progress_queue.put(progress.model_copy())
    return progress


async def run_import_job(
    request: ImportRequest,
    progress_queue: asyncio.Queue,
    cancel_event: asyncio.Event,
) -> None:
    """Run an import as a background job; a failure always ends the stream with an error."""
    try:
        await import_files(request, progress_queue, cancel_event)
    except Exception as e:
        log.exception("Import failed: %s", request.output_dir)
        await progress_queue.put(
            ImportProgress(
                total=len(request.files),
                completed=0,
                status="error",
                # Import-level failure, kept separate from a failed media
                # row so the output folder is not shown as a failed file.
                errors=[_entry("", _reason(e), "import")],
            )
        )
