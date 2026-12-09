"""Unit tests for MOV reconstruction and embedded-JPEG scanning in thumbnails."""

import os
import struct
from io import BytesIO

import pytest
from PIL import Image, ImageOps

from app import thumbnails as t
from app.thumbnails import _reconstruct_mov, _resize_to_jpeg, _scan_largest_jpeg


def _atom(atype: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", len(payload) + 8) + atype + payload


def _jpeg_bytes(mode: str = "RGB", size: int = 128, grid: int = 16) -> bytes:
    # Random colored blocks, not pixel noise: the scanner downsamples to 8x8
    # and rejects near-flat images, which pixel noise averages into.
    src = Image.frombytes(mode, (grid, grid), os.urandom(grid * grid * len(mode)))
    img = src.resize((size, size), Image.NEAREST)
    buf = BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


class TestReconstructMov:
    def test_mdat_size_patched_and_moov_appended(self):
        ftyp = _atom(b"ftyp", b"isom" + b"\x00" * 12)
        mdat_header = struct.pack(">I", 1000) + b"mdat"  # placeholder size
        frame_data = b"\x11" * 100
        head = ftyp + mdat_header + frame_data
        tail = _atom(b"moov", b"\x22" * 12)

        result = _reconstruct_mov(head, tail)

        assert result is not None
        # mdat sits right after ftyp; its size now covers the rest of head.
        assert struct.unpack_from(">I", result, len(ftyp))[0] == len(head) - len(ftyp)
        # moov atom (with its size field) is appended after the head.
        assert result[len(head) :] == tail
        assert len(result) == len(head) + len(tail)

    def test_head_without_mdat_gets_moov_appended(self):
        head = _atom(b"ftyp", b"isom" + b"\x00" * 12)
        tail = _atom(b"moov", b"\x22" * 12)
        assert _reconstruct_mov(head, tail) == head + tail

    def test_bad_atom_size_returns_none(self):
        head = struct.pack(">I", 4) + b"free" + b"\x00" * 8  # size < 8 is invalid
        tail = _atom(b"moov", b"\x22" * 12)
        assert _reconstruct_mov(head, tail) is None

    def test_tail_without_moov_returns_none(self):
        head = _atom(b"ftyp", b"isom" + b"\x00" * 12)
        tail = _atom(b"free", b"\x22" * 12)
        assert _reconstruct_mov(head, tail) is None

    def test_moov_type_at_tail_start_without_size_field_returns_none(self):
        # "moov" within the first 3 bytes cannot have its 4-byte size field.
        head = _atom(b"ftyp", b"isom" + b"\x00" * 12)
        tail = b"moov" + b"\x22" * 12
        assert _reconstruct_mov(head, tail) is None


class TestScanLargestJpeg:
    def test_returns_embedded_color_jpeg(self):
        color = _jpeg_bytes()
        data = b"junk" + color + b"tail"
        assert _scan_largest_jpeg(data) == color

    def test_returns_largest_of_several(self):
        small = _jpeg_bytes(size=128, grid=16)
        large = _jpeg_bytes(size=256, grid=32)
        assert len(small) < len(large)
        data = small + large
        assert _scan_largest_jpeg(data) == large

    def test_grayscale_jpeg_skipped(self):
        gray = _jpeg_bytes(mode="L", size=512, grid=32)
        color = _jpeg_bytes(size=128, grid=16)
        assert len(gray) > len(color)
        data = gray + color
        assert _scan_largest_jpeg(data) == color

    def test_no_jpeg_returns_none(self):
        assert _scan_largest_jpeg(os.urandom(10000)) is None

    def test_tiny_jpeg_ignored(self):
        # Spans under 2000 bytes are not preview candidates.
        tiny = _jpeg_bytes(size=8, grid=2)
        assert len(tiny) < 2000
        assert _scan_largest_jpeg(b"x" + tiny + b"y") is None

    def test_empty_buffer_returns_none(self):
        assert _scan_largest_jpeg(b"") is None

    def test_truncated_jpeg_without_eoi_returns_none(self):
        color = _jpeg_bytes()
        truncated = color[:-20]  # drop the EOI marker
        assert _scan_largest_jpeg(truncated) is None


class TestResizeToJpeg:
    def _big_jpeg(self, w: int, h: int) -> BytesIO:
        buf = BytesIO()
        Image.new("RGB", (w, h), (200, 80, 40)).save(buf, format="JPEG", quality=90)
        buf.seek(0)
        return buf

    def test_jpeg_draft_keeps_size_and_aspect(self):
        out = _resize_to_jpeg(Image.open(self._big_jpeg(4032, 3024)), 128)
        assert Image.open(BytesIO(out)).size == (128, 96)

    def test_jpeg_draft_never_goes_below_requested_size(self):
        out = _resize_to_jpeg(Image.open(self._big_jpeg(1000, 500)), 400)
        assert max(Image.open(BytesIO(out)).size) == 400

    def test_small_image_is_not_upscaled(self):
        out = _resize_to_jpeg(Image.open(self._big_jpeg(100, 80)), 128)
        assert Image.open(BytesIO(out)).size == (100, 80)


class TestHeicShrinksBeforeRotating:
    """HEIC grid thumbnails must shrink before they rotate (issue #38), so the
    embedded thumbnail can be used instead of a full decode."""

    @staticmethod
    def _heic(tmp_path, orientation):
        pytest.importorskip("pillow_heif")
        img = Image.new("RGB", (400, 300), (255, 0, 0))
        img.paste((0, 0, 255), (0, 0, 200, 300))  # left half blue, right half red
        exif = Image.Exif()
        exif[0x0112] = orientation
        path = tmp_path / "o.heic"
        img.save(path, exif=exif.tobytes())
        return path.read_bytes()

    def test_shrinks_before_rotating(self, tmp_path, monkeypatch):
        data = self._heic(tmp_path, 6)
        seen = []
        orig = ImageOps.exif_transpose

        def spy(image, *a, **k):
            seen.append(image.size)
            return orig(image, *a, **k)

        monkeypatch.setattr(ImageOps, "exif_transpose", spy)
        out = t._thumbnail_from_bytes(data, 128)
        assert seen and max(seen[0]) <= 128
        assert max(Image.open(BytesIO(out)).size) <= 128

    @pytest.mark.parametrize("orientation", [1, 3, 6, 8])
    def test_orientation_still_applied(self, tmp_path, orientation):
        data = self._heic(tmp_path, orientation)
        out = Image.open(BytesIO(t._thumbnail_from_bytes(data, 128)))
        portrait = orientation in (6, 8)
        assert (out.height > out.width) == portrait


class TestNoPreview:
    def _run(self, tmp_path, monkeypatch, name, content):
        import asyncio

        monkeypatch.setattr(t, "_DISK_CACHE_DIR", str(tmp_path / "cache"))
        t._grid_cache.clear()
        t._grid_cache.nbytes = 0
        f = tmp_path / name
        f.write_bytes(content)
        return f, asyncio.run

    def test_unreadable_image_raises_and_caches_nothing(self, tmp_path, monkeypatch):
        f, run = self._run(tmp_path, monkeypatch, "bad.jpg", b"not an image")
        with pytest.raises(t.NoPreview):
            run(t.get_thumbnail(str(f), 256, 2024))
        assert (str(f), 256) not in t._grid_cache
        assert t._disk_get(str(f), 256, 2024) is None

    def test_retry_succeeds_once_the_file_is_readable(self, tmp_path, monkeypatch):
        f, run = self._run(tmp_path, monkeypatch, "retry.jpg", b"not an image")
        with pytest.raises(t.NoPreview):
            run(t.get_thumbnail(str(f), 256, 2024))
        f.write_bytes(_jpeg_bytes(size=400))
        data = run(t.get_thumbnail(str(f), 256, 2024))
        assert Image.open(BytesIO(data)).size[0] == 256

    def test_grid_sizes_are_grid_class(self):
        assert all(t._mem_cache(s) is t._grid_cache for s in t._GRID_SIZES)
        assert t._mem_cache(1600) is t._preview_cache


class TestGridThumbnailsYieldToStreams:
    """Grid thumbnails wait for open streams; lightbox previews do not (#111)."""

    def _wait_calls(self, monkeypatch, max_size, path):
        import asyncio

        from app import ios_device

        calls = []

        async def fake_wait():
            calls.append(1)

        async def fake_head_tail(path, head_bytes, tail_bytes):
            return b"head", b""

        monkeypatch.setattr(ios_device, "wait_for_idle_streams", fake_wait)
        monkeypatch.setattr(ios_device, "get_ios_head_tail", fake_head_tail)
        monkeypatch.setattr(t, "_thumbnail_from_bytes_via_tempfile", lambda *a, **k: b"jpeg")
        asyncio.run(t._get_thumbnail_afc(path, max_size))
        return calls

    def test_grid_size_waits(self, monkeypatch):
        assert self._wait_calls(monkeypatch, 128, "afc://u/DCIM/100APPLE/IMG_3101.MOV") == [1]

    def test_lightbox_size_does_not_wait(self, monkeypatch):
        assert self._wait_calls(monkeypatch, 1600, "afc://u/DCIM/100APPLE/IMG_3102.MOV") == []
