import asyncio
import json
import os
import subprocess
import tempfile
from io import BytesIO

from PIL import Image

import app.thumbnails  # noqa: F401  (registers pillow_heif's HEIF opener on import)
from app.ios_device import (
    get_ios_file,
    get_ios_file_size,
    get_ios_head_tail,
    is_afc_path,
    parse_afc_path,
)
from app.models import RAW_EXTENSIONS, STANDARD_EXTENSIONS, VIDEO_EXTENSIONS
from app.thumbnails import _reconstruct_mov

IMAGE_EXTENSIONS = RAW_EXTENSIONS | STANDARD_EXTENSIONS


async def get_file_metadata(path: str, subtype: str | None = None) -> dict:
    """Best-effort file info + EXIF/ffprobe metadata for the 'Get Info' panel.
    Always returns basic file info even if the richer metadata read fails."""
    ext = os.path.splitext(path)[1].lower()
    afc = is_afc_path(path)

    if afc:
        _, device_path = parse_afc_path(path)
        filename = os.path.basename(device_path)
        location = os.path.dirname(device_path).lstrip("/")
        size = await get_ios_file_size(path)
    else:
        filename = os.path.basename(path)
        location = os.path.dirname(path)
        size = os.path.getsize(path) if os.path.isfile(path) else 0

    result = {
        "filename": filename,
        "location": location,
        "size_bytes": size,
        "subtype": subtype,
        "fields": [],
    }

    try:
        if ext in VIDEO_EXTENSIONS:
            if afc:
                head, tail = await get_ios_head_tail(path, 3 * 1024 * 1024, 3 * 1024 * 1024)
                data = _reconstruct_mov(head, tail) or head
                result["fields"] = await asyncio.to_thread(_video_fields_from_bytes, data, ext)
            else:
                result["fields"] = await asyncio.to_thread(_video_fields_from_path, path)
        elif ext in IMAGE_EXTENSIONS:
            data = await get_ios_file(path) if afc else await asyncio.to_thread(_read_file, path)
            result["fields"] = await asyncio.to_thread(_image_fields, data)
    except Exception:
        pass  # best-effort; basic file info above is still returned

    return result


def _read_file(path: str) -> bytes:
    with open(path, "rb") as f:
        return f.read()


# --- Image EXIF -----------------------------------------------------------


def _fmt_exposure(value) -> str:
    try:
        f = float(value)
    except Exception:
        return str(value)
    if f <= 0:
        return str(value)
    return f"1/{round(1 / f)}s" if f < 1 else f"{f:.1f}s"


def _gps_decimal(dms, ref) -> float | None:
    try:
        deg, minutes, seconds = (float(x) for x in dms)
        value = deg + minutes / 60 + seconds / 3600
        return -value if ref in ("S", "W") else value
    except Exception:
        return None


def _image_fields(data: bytes) -> list[list[str]]:
    fields = []
    try:
        img = Image.open(BytesIO(data))
        img.load()
    except Exception:
        return fields

    width, height = img.size
    exif = img.getexif()
    exif_ifd = exif.get_ifd(0x8769) if exif else {}
    gps_ifd = exif.get_ifd(0x8825) if exif else {}

    px_w, px_h = exif_ifd.get(0xA002), exif_ifd.get(0xA003)
    if px_w and px_h:
        width, height = int(px_w), int(px_h)
    fields.append(["Dimensions", f"{width} × {height}"])

    make = str(exif.get(0x010F, "")).strip() if exif else ""
    model = str(exif.get(0x0110, "")).strip() if exif else ""
    if make or model:
        fields.append(["Camera", " ".join(p for p in (make, model) if p)])

    lens = exif_ifd.get(0xA434)
    if lens:
        fields.append(["Lens", str(lens).strip()])

    iso = exif_ifd.get(0x8827)
    if iso:
        fields.append(["ISO", str(iso)])

    f_number = exif_ifd.get(0x829D)
    if f_number:
        fields.append(["Aperture", f"f/{float(f_number):.1f}"])

    exposure = exif_ifd.get(0x829A)
    if exposure:
        fields.append(["Shutter Speed", _fmt_exposure(exposure)])

    focal = exif_ifd.get(0x920A)
    if focal:
        fields.append(["Focal Length", f"{float(focal):.0f}mm"])

    date_taken = exif_ifd.get(0x9003) or (exif.get(0x0132) if exif else None)
    if date_taken:
        fields.append(["Date Taken", str(date_taken).replace(":", "-", 2)])

    if gps_ifd:
        lat = _gps_decimal(gps_ifd.get(2), gps_ifd.get(1))
        lon = _gps_decimal(gps_ifd.get(4), gps_ifd.get(3))
        if lat is not None and lon is not None:
            fields.append(["GPS", f"{lat:.5f}, {lon:.5f}"])

    return fields


# --- Video (ffprobe) -------------------------------------------------------


def _run_ffprobe(path: str) -> dict | None:
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", path],
            capture_output=True,
            timeout=15,
            text=True,
        )
        if result.returncode != 0 or not result.stdout:
            return None
        return json.loads(result.stdout)
    except Exception:
        return None


def _parse_frame_rate(s: str | None) -> float | None:
    if not s or s == "0/0":
        return None
    try:
        num, den = s.split("/")
        den = float(den)
        return float(num) / den if den else None
    except Exception:
        return None


def _fmt_duration(seconds: float) -> str:
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _fields_from_ffprobe(info: dict) -> list[list[str]]:
    fields = []
    fmt = info.get("format", {})
    tags = fmt.get("tags", {})
    video_stream = next(
        (s for s in info.get("streams", []) if s.get("codec_type") == "video"), None
    )

    if video_stream:
        w, h = video_stream.get("width"), video_stream.get("height")
        if w and h:
            fields.append(["Dimensions", f"{w} × {h}"])
        fps = _parse_frame_rate(
            video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate")
        )
        if fps:
            fields.append(["Frame Rate", f"{fps:.0f} fps" if fps == int(fps) else f"{fps:.2f} fps"])
        if video_stream.get("codec_name"):
            fields.append(["Codec", video_stream["codec_name"].upper()])

    duration = fmt.get("duration")
    if duration:
        fields.append(["Duration", _fmt_duration(float(duration))])

    bit_rate = fmt.get("bit_rate")
    if bit_rate:
        fields.append(["Bit Rate", f"{int(bit_rate) / 1_000_000:.1f} Mbps"])

    make = tags.get("com.apple.quicktime.make")
    model = tags.get("com.apple.quicktime.model")
    if make or model:
        fields.append(["Camera", " ".join(p for p in (make, model) if p)])

    if tags.get("com.apple.quicktime.software"):
        fields.append(["Software", tags["com.apple.quicktime.software"]])

    created = tags.get("com.apple.quicktime.creationdate") or tags.get("creation_time")
    if created:
        fields.append(["Date Taken", created])

    if "com.apple.quicktime.cinematic-video" in tags:
        fields.append(["Cinematic", "Yes"])

    return fields


def _video_fields_from_path(path: str) -> list[list[str]]:
    info = _run_ffprobe(path)
    return _fields_from_ffprobe(info) if info else []


def _video_fields_from_bytes(data: bytes, ext: str) -> list[list[str]]:
    with tempfile.NamedTemporaryFile(suffix=ext, delete=True) as tmp:
        tmp.write(data)
        tmp.flush()
        info = _run_ffprobe(tmp.name)
    return _fields_from_ffprobe(info) if info else []
