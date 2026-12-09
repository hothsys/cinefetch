import asyncio
import hashlib
import os
import struct
import subprocess
import tempfile
from collections import OrderedDict
from contextlib import suppress
from io import BytesIO

from app import paths
from app.models import RAW_EXTENSIONS, VIDEO_EXTENSIONS

try:
    import rawpy
except ImportError:
    rawpy = None

from PIL import Image, ImageFile, ImageOps

ImageFile.LOAD_TRUNCATED_IMAGES = True

try:
    import pillow_heif

    pillow_heif.register_heif_opener()
except ImportError:
    pass

# The grid requests one of these, picked from the cell width and the screen's pixel
# density (static/grid.js gridThumbSize); anything larger is a lightbox preview.
_GRID_SIZES = (256, 384)
_GRID_SIZE = _GRID_SIZES[-1]


class NoPreview(Exception):
    """No preview could be made for this file. Nothing is cached, so a later
    request tries again, and the client draws its own placeholder."""


class _ByteCache(OrderedDict):
    """LRU cache capped by total value bytes, oldest evicted first. Splitting
    grid thumbnails from lightbox previews keeps 100-400 KB previews from
    flushing the ~5 KB grid entries, and byte caps bound memory regardless of
    entry size."""

    def __init__(self, cap_bytes: int) -> None:
        super().__init__()
        self.cap_bytes = cap_bytes
        self.nbytes = 0

    def lookup(self, key) -> bytes | None:
        data = self.get(key)
        if data is not None:
            self.move_to_end(key)
        return data

    def store(self, key, data: bytes) -> None:
        if key in self:
            self.nbytes -= len(self[key])
            del self[key]
        self[key] = data
        self.nbytes += len(data)
        while self.nbytes > self.cap_bytes:
            _k, v = self.popitem(last=False)
            self.nbytes -= len(v)


_grid_cache: _ByteCache = _ByteCache(64 * 1024 * 1024)  # ~12,000 grid thumbnails
_preview_cache: _ByteCache = _ByteCache(256 * 1024 * 1024)  # ~650-2,500 previews


def _mem_cache(max_size: int) -> _ByteCache:
    return _grid_cache if max_size <= _GRID_SIZE else _preview_cache


# Decode/demosaic is CPU-bound and parallelizes across cores (Pillow, LibRaw,
# and ffmpeg all release the GIL), so scale it to the machine. Device reads are
# transport-bound (~40 MB/s over AFC), so those stay modest.
_CPU = os.cpu_count() or 4
_local_semaphore = asyncio.Semaphore(max(4, _CPU - 4))  # SD/CF: read fast, decode is the limit
_afc_download_semaphore = asyncio.Semaphore(6)  # iPhone reads: transport-bound
_process_semaphore = asyncio.Semaphore(max(4, _CPU - 4))  # decode/demosaic across cores


def semaphore_stats() -> dict:
    """Available permits per thumbnail semaphore (0 means saturated), for
    /api/debug/pool (#92). Reads the private counter; debug use only."""
    return {
        "local": _local_semaphore._value,
        "afc_download": _afc_download_semaphore._value,
        "process": _process_semaphore._value,
    }


# --- Persistent on-disk thumbnail cache ---------------------------------
# Survives server restarts so the expensive device read + decode happens once
# per file, ever. Keyed by a hash of path + size (DCIM files are immutable).
_DISK_CACHE_DIR = os.path.join(paths.cache_dir(), "thumbnails")
# The old 100 MB disk budget is split per class: grid thumbnails are worth
# keeping persistent, previews were pushing them out.
_DISK_CAPS = {"grid": 75 * 1024 * 1024, "preview": 25 * 1024 * 1024}
_disk_writes_since_check = {"grid": 0, "preview": 0}


def _year_folder(year: int | None) -> str:
    # Mirror the app's year taxonomy; files without a usable date go to "unknown".
    return str(year) if year and year > 1900 else "unknown"


def _disk_kind(max_size: int) -> str:
    return "grid" if max_size <= _GRID_SIZE else "preview"


def _disk_path(file_path: str, max_size: int, year: int | None) -> str:
    # "|2": entries written before placeholders stopped being cached are never read again
    name = hashlib.sha1(f"{file_path}|{max_size}|2".encode()).hexdigest() + ".jpg"
    return os.path.join(_DISK_CACHE_DIR, _disk_kind(max_size), _year_folder(year), name)


def _disk_get(file_path: str, max_size: int, year: int | None) -> bytes | None:
    try:
        with open(_disk_path(file_path, max_size, year), "rb") as f:
            return f.read()
    except OSError:
        return None


def _disk_put(file_path: str, max_size: int, data: bytes, year: int | None) -> None:
    kind = _disk_kind(max_size)
    try:
        dest = _disk_path(file_path, max_size, year)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        tmp = dest + ".tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, dest)
        _disk_writes_since_check[kind] += 1
        if _disk_writes_since_check[kind] >= 100:
            _disk_writes_since_check[kind] = 0
            _enforce_disk_cap(kind)
    except OSError:
        pass


def _enforce_disk_cap(kind: str) -> None:
    """Evict oldest-first to 80% of this class's cap. Scoped per class, so a
    full preview cache never evicts grid thumbnails."""
    cap = _DISK_CAPS[kind]
    base = os.path.join(_DISK_CACHE_DIR, kind)
    try:
        entries = []
        total = 0
        for root, _dirs, names in os.walk(base):
            for name in names:
                fp = os.path.join(root, name)
                try:
                    st = os.stat(fp)
                except OSError:
                    continue
                entries.append((st.st_mtime, st.st_size, fp))
                total += st.st_size
        if total <= cap:
            return
        entries.sort()  # oldest first
        target = int(cap * 0.8)
        for _mtime, size, fp in entries:
            if total <= target:
                break
            try:
                os.remove(fp)
                total -= size
            except OSError:
                pass
    except OSError:
        pass


def purge_legacy_layout() -> int:
    """Delete thumbnails cached under the old layout (`thumbnails/<year>/*.jpg`).

    Those files are never read again and never evicted. Only `.jpg` files in
    folders named with four digits or `unknown` directly under the cache root
    are removed, then the folder if it ends up empty. `grid/`, `preview/` and
    anything else is left alone. Returns the number of files removed.
    """
    removed = 0
    try:
        entries = list(os.scandir(_DISK_CACHE_DIR))
    except OSError:
        return 0
    for entry in entries:
        legacy = (len(entry.name) == 4 and entry.name.isdigit()) or entry.name == "unknown"
        if not legacy or entry.is_symlink() or not entry.is_dir():
            continue
        with suppress(OSError):
            for f in os.scandir(entry.path):
                if f.name.endswith(".jpg") and f.is_file(follow_symlinks=False):
                    os.remove(f.path)
                    removed += 1
        with suppress(OSError):
            os.rmdir(entry.path)
    return removed


def clear_disk_cache() -> int:
    """Delete all cached thumbnails (disk + in-memory). Returns files removed."""
    import shutil

    count = 0
    with suppress(OSError):
        count = len(os.listdir(_DISK_CACHE_DIR))
    with suppress(OSError):
        shutil.rmtree(_DISK_CACHE_DIR)
    _grid_cache.clear()
    _preview_cache.clear()
    _grid_cache.nbytes = 0
    _preview_cache.nbytes = 0
    return count


# EXIF orientation value -> sequence of PIL transpose ops (matches exif_transpose)
_ORIENT_OPS = {
    2: [Image.FLIP_LEFT_RIGHT],
    3: [Image.ROTATE_180],
    4: [Image.FLIP_TOP_BOTTOM],
    5: [Image.FLIP_LEFT_RIGHT, Image.ROTATE_90],
    6: [Image.ROTATE_270],
    7: [Image.FLIP_LEFT_RIGHT, Image.ROTATE_270],
    8: [Image.ROTATE_90],
}


def _resize_to_jpeg(img: Image.Image, max_size: int, orientation: int | None = None) -> bytes:
    if img.format == "JPEG":
        # Draft mode makes libjpeg decode at 1/2, 1/4 or 1/8 scale, never below
        # max_size, so a grid thumbnail skips most of the full-size decode.
        img.draft("RGB", (max_size, max_size))
    if img.format == "HEIF":
        # Shrink first: thumbnail() on a not-yet-loaded HEIC decodes the embedded
        # thumbnail when it is large enough, instead of the full image. Rotating
        # first would force the full decode. Resizing and rotating commute.
        img.thumbnail((max_size, max_size), Image.LANCZOS)
    if orientation and orientation in _ORIENT_OPS:
        for op in _ORIENT_OPS[orientation]:
            img = img.transpose(op)
    else:
        img = ImageOps.exif_transpose(img)
    img.thumbnail((max_size, max_size), Image.LANCZOS)
    if img.mode != "RGB":
        img = img.convert("RGB")
    buf = BytesIO()
    img.save(buf, format="JPEG", quality=80)
    return buf.getvalue()


# Only do the expensive full demosaic for large (on-demand preview) requests;
# a lightbox demosaic also paints the grid size back into the grid cache.


def _demosaic_two(
    file_bytes: bytes, ext: str, max_size: int, grid_sizes: tuple[int, ...]
) -> tuple[bytes, dict[int, bytes]]:
    """Full RAW demosaic: slow (~2s) and memory-heavy, done once, then resized
    to the requested size and every grid size so a lightbox preview also
    yields the grid thumbnails without demosaicing twice. Returns
    (requested_bytes, {grid_size: bytes} for the grid sizes other than the
    requested one)."""
    with tempfile.NamedTemporaryFile(suffix=ext, delete=True) as tmp:
        tmp.write(file_bytes)
        tmp.flush()
        with _suppress_c_stderr():
            raw = rawpy.imread(tmp.name)
            try:
                rgb = raw.postprocess(half_size=True, use_camera_wb=True)
            finally:
                raw.close()
    img = Image.fromarray(rgb)
    data = _resize_to_jpeg(img, max_size)
    grids = {g: _resize_to_jpeg(img, g) for g in grid_sizes if g != max_size}
    return data, grids


def _thumbnail_raw(file_path: str, max_size: int) -> bytes:
    if rawpy is None:
        raise NoPreview("rawpy is not installed")
    raw = rawpy.imread(file_path)
    try:
        thumb = raw.extract_thumb()
        if thumb.format == rawpy.ThumbFormat.JPEG:
            img = Image.open(BytesIO(thumb.data))
        else:
            img = Image.fromarray(thumb.data)
    except Exception:
        rgb = raw.postprocess()
        img = Image.fromarray(rgb)
    finally:
        raw.close()
    return _resize_to_jpeg(img, max_size)


def _heic_orientation(file_bytes: bytes, img: Image.Image) -> int:
    """Effective orientation to apply to a decoded HEIC. pillow_heif applies the
    container 'irot' rotation box but NOT the EXIF orientation tag. So:
      - if an 'irot' box is present, pixels are already upright -> 1 (no-op)
      - otherwise the rotation lives only in EXIF -> apply original_orientation
    """
    oo = img.info.get("original_orientation")
    if oo and oo != 1 and b"irot" not in file_bytes[:131072]:
        return oo
    return 1


def _thumbnail_from_bytes(
    file_bytes: bytes, max_size: int, orientation: int | None = None
) -> bytes:
    img = Image.open(BytesIO(file_bytes))
    if orientation is None and img.info.get("original_orientation"):
        orientation = _heic_orientation(file_bytes, img)
    return _resize_to_jpeg(img, max_size, orientation)


def _thumbnail_from_heic_extent(
    head: bytes,
    extents: list[tuple[int, int]],
    chunks: list[bytes],
    max_end: int,
    max_size: int,
) -> bytes | None:
    """Decode a HEIC's embedded thumbnail from its head and extent bytes.
    None (the caller reads the whole file) when the decode is not the
    thumbnail. No rotation: the camera stores the thumbnail upright, and the
    sparse buffer carries no EXIF, so exif_transpose is a no-op here."""
    from app.heic import decode_thumbnail

    try:
        img = decode_thumbnail(head, extents, chunks, max_end, max_size)
    except Exception:
        return None
    return _resize_to_jpeg(img, max_size)


def _thumbnail_from_path(file_path: str, max_size: int) -> bytes:
    ext = os.path.splitext(file_path)[1].lower()
    if ext in (".heic", ".heif"):
        with open(file_path, "rb") as f:
            return _thumbnail_from_bytes(f.read(), max_size)
    img = Image.open(file_path)
    return _resize_to_jpeg(img, max_size)


def _thumbnail_video(file_path: str, max_size: int) -> bytes:
    for ss in ("00:00:01", "00:00:00"):
        try:
            result = subprocess.run(
                [
                    "ffmpeg",
                    "-probesize",
                    "20M",
                    "-analyzeduration",
                    "20M",
                    "-ss",
                    ss,
                    "-i",
                    file_path,
                    "-frames:v",
                    "1",
                    "-f",
                    "image2pipe",
                    "-vcodec",
                    "mjpeg",
                    "pipe:1",
                ],
                capture_output=True,
                timeout=15,
            )
            if result.returncode == 0 and result.stdout:
                img = Image.open(BytesIO(result.stdout))
                return _resize_to_jpeg(img, max_size)
        except Exception:
            pass
    raise NoPreview("no video frame")


def _reconstruct_mov(head: bytes, tail: bytes) -> bytes | None:
    """iPhone MOVs place the moov atom at the end. Rebuild a decodable file
    from just the head (frame data at original offsets) + moov from the tail:
    truncate the mdat atom size so ffmpeg reads head then finds the appended
    moov, whose first-frame sample offsets still point into the head."""
    import struct as _struct

    pos = 0
    out = bytearray(head)
    while pos + 8 <= len(head):
        asize = _struct.unpack_from(">I", head, pos)[0]
        atype = head[pos + 4 : pos + 8]
        if atype == b"mdat":
            _struct.pack_into(">I", out, pos, len(head) - pos)
            break
        if asize < 8:
            return None
        pos += asize
    mpos = tail.rfind(b"moov")
    if mpos < 4:
        return None
    return bytes(out) + tail[mpos - 4 :]


class _suppress_c_stderr:
    """Silence C-library (libraw/ffmpeg) writes to fd 2 that bypass Python."""

    def __enter__(self):
        self._devnull = os.open(os.devnull, os.O_WRONLY)
        self._saved = os.dup(2)
        os.dup2(self._devnull, 2)

    def __exit__(self, *exc):
        os.dup2(self._saved, 2)
        os.close(self._saved)
        os.close(self._devnull)


def _thumbnail_from_bytes_via_tempfile(
    file_bytes: bytes, ext: str, max_size: int, processor
) -> bytes:
    with tempfile.NamedTemporaryFile(suffix=ext, delete=True) as tmp:
        tmp.write(file_bytes)
        tmp.flush()
        with _suppress_c_stderr():
            return processor(tmp.name, max_size)


# Max bytes to read from a RAW file, enough for the embedded JPEG preview
# (Apple ProRAW stores an ~18-25MB full-res JPEG preview near the file start)
_RAW_PREVIEW_BYTES = 32 * 1024 * 1024
# Some ProRAW variants keep JPEG previews in SubIFDs a few MB in; scan this much.
_RAW_SCAN_BYTES = 5 * 1024 * 1024


def _scan_largest_jpeg(data: bytes) -> bytes | None:
    """Find the largest *decodable* embedded JPEG (SOI…EOI) in a byte buffer.
    Works for DNG variants whose preview isn't a standard strip the TIFF parser
    catches. Validates by decoding, since a stray SOI/EOI pair inside tiled raw
    data can form a large but invalid span."""
    import re

    candidates = []
    for m in re.finditer(b"\xff\xd8\xff", data):
        start = m.start()
        end = data.find(b"\xff\xd9", start)
        if end < 0:
            continue
        length = end + 2 - start
        if length < 2000:
            continue
        candidates.append((length, start))
    candidates.sort(reverse=True)  # largest first
    for length, start in candidates[:12]:
        chunk = data[start : start + length]
        try:
            img = Image.open(BytesIO(chunk))
            img.load()
            # Skip grayscale depth/gain/matte maps that ProRAW embeds, since they
            # aren't real previews. Require an actual color image.
            if img.mode in ("L", "LA", "1") or "transparency" in img.info:
                continue
            sample = img.convert("RGB").resize((8, 8))
            px = list(sample.getdata())
            if max(max(p) - min(p) for p in px) < 12:
                continue  # effectively grayscale
            return chunk
        except Exception:
            continue
    return None


def _dng_orientation(header: bytes) -> int:
    try:
        endian = "<" if header[:2] == b"II" else ">"
        off = struct.unpack_from(endian + "I", header, 4)[0]
        count = struct.unpack_from(endian + "H", header, off)[0]
        for i in range(count):
            e = off + 2 + i * 12
            tag = struct.unpack_from(endian + "H", header, e)[0]
            if tag == 0x0112:
                return struct.unpack_from(endian + "H", header, e + 8)[0] or 1
    except Exception:
        pass
    return 1


async def get_thumbnail(file_path: str, max_size: int = 200, year: int | None = None) -> bytes:
    from app.ios_device import is_afc_path

    cache_key = (file_path, max_size)
    cache = _mem_cache(max_size)
    # 1. in-memory cache
    hit = cache.lookup(cache_key)
    if hit is not None:
        return hit
    # 2. persistent disk cache (organized into year folders, mirroring the UI)
    disk = _disk_get(file_path, max_size, year)
    if disk is not None:
        cache.store(cache_key, disk)
        return disk

    # 3. generate
    if is_afc_path(file_path):
        data = await _get_thumbnail_afc(file_path, max_size, year)
    else:
        ext = os.path.splitext(file_path)[1].lower()
        async with _local_semaphore:
            try:
                if ext in RAW_EXTENSIONS:
                    data = await asyncio.to_thread(_thumbnail_raw, file_path, max_size)
                elif ext in VIDEO_EXTENSIONS:
                    data = await asyncio.to_thread(_thumbnail_video, file_path, max_size)
                else:
                    data = await asyncio.to_thread(_thumbnail_from_path, file_path, max_size)
            except Exception as exc:
                raise NoPreview(str(exc)) from exc
        cache.store(cache_key, data)

    # 4. write-through to disk cache
    _disk_put(file_path, max_size, data, year)
    return data


_JPEG_EXTS = {".jpg", ".jpeg"}
_EXIF_HEADER_SIZE = 128 * 1024
_DNG_HEADER_SIZE = 256 * 1024

# HEIC grid thumbnails: parse the head for the embedded thumbnail's extent,
# then read only that range instead of the whole file. _HEIC_THUMB_MIN_FILE
# keeps the extra round trips for files where a full read is cheap anyway.
_HEIC_EXTS = (".heic", ".heif")
_HEIC_HEAD_SIZE = 256 * 1024
_HEIC_THUMB_MIN_FILE = 3 * 1024 * 1024
_HEIC_THUMB_MAX_REQUEST = 384
_HEIC_SPARSE_CAP = 128 * 1024 * 1024


def _find_dng_preview(header: bytes) -> tuple[int, int, int] | None:
    """Parse a DNG/TIFF header and return (offset, length, orientation) of the
    largest embedded JPEG preview strip, or None. Lets us read just the preview
    instead of the full multi-hundred-MB RAW file."""
    if header[:2] == b"II":
        endian = "<"
    elif header[:2] == b"MM":
        endian = ">"
    else:
        return None

    best = None  # (pixels, offset, length)
    orientation = 1

    def read_ifd(off, depth=0):
        nonlocal best, orientation
        if off <= 0 or off + 2 > len(header) or depth > 6:
            return
        try:
            count = struct.unpack_from(endian + "H", header, off)[0]
        except struct.error:
            return
        if count > 300:
            return
        w = h = comp = so = sbc = None
        subs = []
        for i in range(count):
            e = off + 2 + i * 12
            if e + 12 > len(header):
                break
            tag, _typ, cnt = struct.unpack_from(endian + "HHI", header, e)
            val = struct.unpack_from(endian + "I", header, e + 8)[0]
            sval = struct.unpack_from(endian + "H", header, e + 8)[0]
            if tag == 0x0100:
                w = val
            elif tag == 0x0101:
                h = val
            elif tag == 0x0103:
                comp = sval
            elif tag == 0x0111:
                so = val
            elif tag == 0x0117:
                sbc = val
            elif tag == 0x0112:
                if sval:
                    orientation = sval
            elif tag == 0x014A:
                if cnt == 1:
                    subs.append(val)
                else:
                    for j in range(cnt):
                        if val + j * 4 + 4 <= len(header):
                            subs.append(struct.unpack_from(endian + "I", header, val + j * 4)[0])
        if comp in (6, 7) and so and sbc:
            pixels = (w or 0) * (h or 0)
            if best is None or pixels > best[0]:
                best = (pixels, so, sbc)
        nxt = off + 2 + count * 12
        if nxt + 4 <= len(header):
            n = struct.unpack_from(endian + "I", header, nxt)[0]
            if n:
                read_ifd(n, depth + 1)
        for s in subs:
            read_ifd(s, depth + 1)

    try:
        first = struct.unpack_from(endian + "I", header, 4)[0]
        read_ifd(first)
    except struct.error:
        return None
    if best is None:
        return None
    return best[1], best[2], orientation


def _parse_exif_tiff(tiff: bytes) -> tuple[int, bytes | None, tuple[int, int] | None]:
    """Parse an EXIF TIFF block, returning (orientation, thumbnail_jpeg_bytes,
    main_dims). The thumbnail is referenced by IFD1 tags 0x0201/0x0202;
    main_dims comes from the ExifIFD PixelXDimension/PixelYDimension."""
    endian = "<" if tiff[:2] == b"II" else ">"
    orientation = 1
    thumb = None
    main_dims = None  # (width, height) of the real image, from the ExifIFD
    ifd0 = struct.unpack_from(endian + "I", tiff, 4)[0]

    def read_ifd(off):
        nonlocal orientation, main_dims
        count = struct.unpack_from(endian + "H", tiff, off)[0]
        jpeg_off = jpeg_len = exif_ifd = None
        px_w = px_h = None
        for i in range(count):
            e = off + 2 + i * 12
            tag = struct.unpack_from(endian + "H", tiff, e)[0]
            sval = struct.unpack_from(endian + "H", tiff, e + 8)[0]
            lval = struct.unpack_from(endian + "I", tiff, e + 8)[0]
            if tag == 0x0112:
                if sval:
                    orientation = sval
            elif tag == 0x0201:
                jpeg_off = lval
            elif tag == 0x0202:
                jpeg_len = lval
            elif tag == 0x8769:
                exif_ifd = lval
            elif tag == 0xA002:  # PixelXDimension
                px_w = lval
            elif tag == 0xA003:  # PixelYDimension
                px_h = lval
        if px_w and px_h:
            main_dims = (px_w, px_h)
        next_off = struct.unpack_from(endian + "I", tiff, off + 2 + count * 12)[0]
        return jpeg_off, jpeg_len, next_off, exif_ifd

    _, _, ifd1, exif_ifd = read_ifd(ifd0)
    if exif_ifd:  # ExifIFD holds PixelXDimension/PixelYDimension (real size)
        read_ifd(exif_ifd)
    if ifd1:
        jpeg_off, jpeg_len, _, _ = read_ifd(ifd1)
        if jpeg_off and jpeg_len and jpeg_off + jpeg_len <= len(tiff):
            thumb = tiff[jpeg_off : jpeg_off + jpeg_len]
    return orientation, thumb, main_dims


def _thumbnail_from_exif(header_bytes: bytes, max_size: int) -> bytes | None:
    """Extract the embedded EXIF thumbnail by walking JPEG markers directly,
    without asking Pillow to parse the (truncated) full file. iPhone photos
    append many large APP1 metadata segments after the EXIF one, so we locate
    just the first EXIF APP1 and read its embedded thumbnail + orientation."""
    try:
        data = header_bytes
        if data[:2] != b"\xff\xd8":
            return None
        pos = 2
        while pos + 4 <= len(data):
            if data[pos] != 0xFF:
                return None
            marker = data[pos + 1]
            if marker == 0xDA or marker == 0xD9:  # SOS / EOI
                return None
            seg_len = int.from_bytes(data[pos + 2 : pos + 4], "big")
            end = pos + 2 + seg_len
            if marker == 0xE1 and data[pos + 4 : pos + 10] == b"Exif\x00\x00":
                if end > len(data):
                    return None  # EXIF segment extends past what we read
                tiff = data[pos + 10 : end]
                orientation, thumb, main_dims = _parse_exif_tiff(tiff)
                if not thumb:
                    return None
                img = Image.open(BytesIO(thumb))
                # Some iPhone EXIF thumbnails are stored as a square with the
                # full scene squashed in. Un-squash to the real aspect ratio.
                if main_dims and main_dims[0] and main_dims[1]:
                    mw, mh = main_dims
                    tw, th = img.size
                    if abs((tw / th) - (mw / mh)) > 0.05:
                        base = max(img.size)
                        if mw >= mh:
                            new = (base, max(1, round(base * mh / mw)))
                        else:
                            new = (max(1, round(base * mw / mh)), base)
                        img = img.resize(new, Image.LANCZOS)
                return _resize_to_jpeg(img, max_size, orientation)
            pos = end
        return None
    except Exception:
        return None


async def _get_thumbnail_afc(file_path: str, max_size: int, year: int | None = None) -> bytes:
    cache_key = (file_path, max_size)
    cache = _mem_cache(max_size)
    hit = cache.lookup(cache_key)
    if hit is not None:
        return hit

    if max_size <= _GRID_SIZE:
        # Playback wins the cable: a grid thumbnail that needs a phone read
        # waits for open /api/file streams to drain (#111). Cache hits above
        # and lightbox previews (larger sizes) are unaffected.
        from app.ios_device import wait_for_idle_streams

        await wait_for_idle_streams()

    ext = os.path.splitext(file_path)[1].lower()

    if ext in VIDEO_EXTENSIONS:
        try:
            async with _afc_download_semaphore:
                from app.ios_device import get_ios_head_tail

                head, tail = await get_ios_head_tail(
                    file_path, head_bytes=8 * 1024 * 1024, tail_bytes=3 * 1024 * 1024
                )
            video_bytes = _reconstruct_mov(head, tail) if tail else head
            if video_bytes is None:
                video_bytes = head
            async with _process_semaphore:
                data = await asyncio.to_thread(
                    _thumbnail_from_bytes_via_tempfile, video_bytes, ext, max_size, _thumbnail_video
                )
        except Exception as exc:
            raise NoPreview(str(exc)) from exc
        cache.store(cache_key, data)
        return data

    try:
        async with _afc_download_semaphore:
            from app.ios_device import get_ios_file

            if ext in _JPEG_EXTS:
                header = await get_ios_file(file_path, max_bytes=_EXIF_HEADER_SIZE)
                data = await asyncio.to_thread(_thumbnail_from_exif, header, max_size)
                if data:
                    cache.store(cache_key, data)
                    return data

            # HEIC: the embedded ~320px thumbnail sits in its own extent, so
            # a head read plus one ranged read replaces the whole-file
            # download. Any parse or decode problem falls through to the full
            # read below. Lightbox sizes skip this: they want the real pixels.
            if ext in _HEIC_EXTS and max_size <= _HEIC_THUMB_MAX_REQUEST:
                try:
                    from app.heic import find_thumbnail
                    from app.ios_device import get_ios_ranges

                    head = await get_ios_file(file_path, max_bytes=_HEIC_HEAD_SIZE)
                    found = await asyncio.to_thread(find_thumbnail, head)
                    if found is not None:
                        extents, max_end = found
                        if _HEIC_THUMB_MIN_FILE <= max_end <= _HEIC_SPARSE_CAP:
                            chunks = await get_ios_ranges(file_path, extents)
                            data = await asyncio.to_thread(
                                _thumbnail_from_heic_extent,
                                head,
                                extents,
                                chunks,
                                max_end,
                                max_size,
                            )
                            if data is not None:
                                cache.store(cache_key, data)
                                return data
                except Exception:
                    pass  # fall through to the whole-file read

            # RAW: parse the DNG/TIFF header to locate the embedded JPEG
            # preview, then read only those bytes (avoids the 100MB+ full file)
            if ext in RAW_EXTENSIONS:
                header = await get_ios_file(file_path, max_bytes=_DNG_HEADER_SIZE)
                loc = _find_dng_preview(header)
                if loc:
                    offset, length, orientation = loc
                    if offset + length <= len(header):
                        preview = header[offset : offset + length]
                    else:
                        raw = await get_ios_file(file_path, max_bytes=offset + length)
                        preview = raw[offset : offset + length]
                    data = await asyncio.to_thread(
                        _thumbnail_from_bytes, preview, max_size, orientation
                    )
                    cache.store(cache_key, data)
                    return data
                # Fallback: ProRAW keeps JPEG previews in SubIFDs a few MB in;
                # read a bounded chunk and scan for the largest embedded JPEG.
                scan = await get_ios_file(file_path, max_bytes=_RAW_SCAN_BYTES)
                preview = _scan_largest_jpeg(scan)
                if preview:
                    orientation = _dng_orientation(scan)
                    data = await asyncio.to_thread(
                        _thumbnail_from_bytes, preview, max_size, orientation
                    )
                    cache.store(cache_key, data)
                    return data
                # No embedded color preview (ProRAW), so demosaic the full raw.
                # This is deferred on the frontend's "expensive" queue lanes
                # (RAW/video load behind cheap thumbnails), so it never blocks
                # active scrolling, and the result is cached to disk + pre-warmed.
                full = await get_ios_file(file_path)
                async with _process_semaphore:
                    data, grids = await asyncio.to_thread(
                        _demosaic_two, full, ext, max_size, _GRID_SIZES
                    )
                # Reuse the same decode to also populate the grid thumbnail, so a
                # lightbox demosaic paints its result back to the grid cell.
                for grid_size, grid in grids.items():
                    _grid_cache.store((file_path, grid_size), grid)
                    _disk_put(file_path, grid_size, grid, year)
                cache.store(cache_key, data)
                return data
            else:
                file_bytes = await get_ios_file(file_path)
    except Exception as exc:
        raise NoPreview(str(exc)) from exc

    async with _process_semaphore:
        try:
            if ext in RAW_EXTENSIONS:
                data = await asyncio.to_thread(
                    _thumbnail_from_bytes_via_tempfile, file_bytes, ext, max_size, _thumbnail_raw
                )
            else:
                data = await asyncio.to_thread(_thumbnail_from_bytes, file_bytes, max_size)
        except Exception as exc:
            raise NoPreview(str(exc)) from exc

    cache.store(cache_key, data)
    return data
