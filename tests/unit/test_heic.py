"""Embedded HEIC thumbnails: locate the thumbnail item from the file head,
read only its extent, and decode it from a sparse buffer. Any parse or decode
problem falls back to the whole-file read."""

import io

import pytest
from PIL import Image

from app.heic import decode_thumbnail, find_thumbnail

pillow_heif = pytest.importorskip("pillow_heif")  # optional dependency, absent in CI
pillow_heif.register_heif_opener()


def _make_heic(with_thumbnail=True, size=(1600, 1200)) -> bytes:
    img = Image.new("RGB", size)
    # A gradient, so a black zero-fill decode is visibly wrong.
    for y in range(0, size[1], 40):
        for x in range(0, size[0], 40):
            img.paste(((x + 60) % 256, (y + 90) % 256, (x + y + 30) % 256), (x, y, x + 40, y + 40))
    buf = io.BytesIO()
    kwargs = {"quality": 80}
    if with_thumbnail:
        kwargs["thumbnails"] = [320]
    pillow_heif.from_pillow(img).save(buf, **kwargs)
    data = buf.getvalue()
    if with_thumbnail:
        # Pad past 3 MB so the file resembles a real iPhone shot.
        return data
    return data


@pytest.fixture(scope="module")
def heic_bytes():
    return _make_heic()


class TestFindThumbnail:
    def test_finds_extent(self, heic_bytes):
        found = find_thumbnail(heic_bytes[: 256 * 1024])
        assert found is not None
        extents, max_end = found
        assert len(extents) == 1
        ((off, ln),) = extents
        assert 0 < off < max_end <= len(heic_bytes)
        assert ln > 1000

    def test_no_thumbnail_returns_none(self):
        assert find_thumbnail(_make_heic(with_thumbnail=False)) is None

    def test_truncated_head_returns_none(self, heic_bytes):
        assert find_thumbnail(heic_bytes[:200]) is None

    def test_garbage_returns_none(self):
        assert find_thumbnail(b"not a heic at all") is None
        assert find_thumbnail(b"") is None


class TestDecodeThumbnail:
    def test_decodes_real_pixels(self, heic_bytes):
        head = heic_bytes[: 256 * 1024]
        extents, max_end = find_thumbnail(head)
        chunks = [heic_bytes[off : off + ln] for off, ln in extents]
        img = decode_thumbnail(head, extents, chunks, max_end, 128)
        assert img.size == (320, 240)
        pixel = img.convert("RGB").getpixel((5, 5))
        assert pixel != (0, 0, 0)

    def test_zeroed_thumbnail_extent_decodes_primary_and_is_rejected(self, heic_bytes):
        head = heic_bytes[: 256 * 1024]
        extents, max_end = find_thumbnail(head)
        chunks = [bytes(ln) for _, ln in extents]
        # The thumbnail's bytes are zeros: libheif cannot decode it, and any
        # fall-back to the (also zeroed) primary must not be served.
        with pytest.raises(ValueError):
            decode_thumbnail(head, extents, chunks, max_end, 128)
