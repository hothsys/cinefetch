"""Read an iPhone HEIC's embedded thumbnail without downloading the whole file.

iPhone HEICs carry a thumbnail item (about 320 px) linked to the primary image
by an iref 'thmb' reference. The meta box describing every item sits in the
file head, so a bounded head read plus one ranged read of the thumbnail's
extent replaces a multi-MB AFC download for a grid cell.

libheif needs a coherent file: every extent named in iloc must be within the
buffer it parses. So decoding builds a sparse buffer of zero bytes up to the
last extent's end, copies in the head (the meta box) and the thumbnail extent,
and opens that. The primary image's bytes stay zeros; a decode that fell back
to the primary would render black, so the caller rejects anything decoded far
larger than a thumbnail and reads the whole file instead.
"""

import struct
from collections.abc import Sequence
from io import BytesIO

from PIL import Image


def _boxes(buf: bytes | bytearray, start: int, end: int):
    """Yield (pos, size, header_size, type) for each box in buf[start:end]."""
    pos = start
    while pos + 8 <= end:
        size, typ = struct.unpack_from(">I4s", buf, pos)
        hdr = 8
        if size == 1:
            if pos + 16 > end:
                return
            size = struct.unpack_from(">Q", buf, pos + 8)[0]
            hdr = 16
        elif size == 0:
            size = end - pos
        if size < hdr or pos + size > end:
            return
        yield pos, size, hdr, typ
        pos += size


def find_thumbnail(head: bytes) -> tuple[list[tuple[int, int]], int] | None:
    """Locate the embedded thumbnail from a HEIC head buffer.

    Returns (extents, max_end): the thumbnail item's (offset, length) extents
    and the end of the last extent in the file, the sparse buffer size the
    decoder needs. None when the head holds no usable thumbnail description;
    the caller then reads the whole file as before.
    """
    try:
        return _find_thumbnail(head)
    except (ValueError, struct.error, IndexError, OverflowError):
        return None


def _find_thumbnail(head: bytes) -> tuple[list[tuple[int, int]], int] | None:
    meta = None
    for pos, size, hdr, typ in _boxes(head, 0, len(head)):
        if typ == b"meta":
            meta = (pos, size, hdr)
            break
    if meta is None:
        return None
    pos, size, hdr = meta

    primary_id = None
    thumb_id = None
    iloc: dict[int, list[tuple[int, int]]] = {}
    for cpos, csize, chdr, ctyp in _boxes(head, pos + hdr + 4, pos + size):
        p = cpos + chdr  # FullBox payload: version(1) flags(3)
        ver = head[p]
        if ctyp == b"pitm":
            primary_id = struct.unpack_from(">H" if ver == 0 else ">I", head, p + 4)[0]
        elif ctyp == b"iref":
            for rpos, _rsize, rhdr, rtyp in _boxes(head, p + 4, cpos + csize):
                rp = rpos + rhdr
                if ver == 0:
                    frm = struct.unpack_from(">H", head, rp)[0]
                    rcnt = struct.unpack_from(">H", head, rp + 2)[0]
                    tos = struct.unpack_from(f">{rcnt}H", head, rp + 4)
                else:
                    frm = struct.unpack_from(">I", head, rp)[0]
                    rcnt = struct.unpack_from(">H", head, rp + 4)[0]
                    tos = struct.unpack_from(f">{rcnt}H", head, rp + 6)
                if rtyp != b"thmb" or not rcnt:
                    continue
                # The reference can point either way: from the primary to its
                # thumbnail, or from the thumbnail to the primary.
                if frm == primary_id:
                    thumb_id = tos[0]
                elif primary_id in tos:
                    thumb_id = frm
        elif ctyp == b"iloc":
            off_size, len_size = head[p + 4] >> 4, head[p + 4] & 0xF
            base_size = head[p + 5] >> 4
            idx_size = head[p + 5] & 0xF if ver in (1, 2) else 0
            q = p + 6
            if ver < 2:
                (count,) = struct.unpack_from(">H", head, q)
                q += 2
            else:
                (count,) = struct.unpack_from(">I", head, q)
                q += 4
            if count > 1000:
                raise ValueError("implausible item count")
            for _ in range(count):
                if ver < 2:
                    (iid,) = struct.unpack_from(">H", head, q)
                    q += 2
                else:
                    (iid,) = struct.unpack_from(">I", head, q)
                    q += 4
                if ver in (1, 2):
                    (construction,) = struct.unpack_from(">H", head, q)
                    q += 2
                    if construction & 0xF != 0:
                        raise ValueError("unsupported construction method")
                q += 2  # data_reference_index
                base = int.from_bytes(head[q : q + base_size], "big")
                q += base_size
                (ecnt,) = struct.unpack_from(">H", head, q)
                q += 2
                extents = []
                for _ in range(ecnt):
                    if ver in (1, 2) and idx_size:
                        q += idx_size
                    eoff = int.from_bytes(head[q : q + off_size], "big")
                    q += off_size
                    elen = int.from_bytes(head[q : q + len_size], "big")
                    q += len_size
                    extents.append((base + eoff, elen))
                iloc[iid] = extents

    if thumb_id is None or thumb_id not in iloc:
        return None
    extents = iloc[thumb_id]
    if not extents or any(ln <= 0 for _, ln in extents):
        return None
    max_end = max(off + ln for exts in iloc.values() for off, ln in exts)
    return extents, max_end


def decode_thumbnail(
    head: bytes,
    extents: Sequence[tuple[int, int]],
    chunks: Sequence[bytes],
    max_end: int,
    size: int,
) -> Image.Image:
    """Decode the embedded thumbnail to at least size px on its long edge.

    head is the file head (meta box), chunks the bytes of each extent in
    extents, and max_end the sparse buffer size from find_thumbnail. Raises
    ValueError when the decode is not the embedded thumbnail (libheif fell
    back to the primary image, whose bytes are zeros here); the caller then
    reads the whole file instead.
    """
    sparse = bytearray(max_end)
    head_end = min(len(head), max_end)
    sparse[:head_end] = head[:head_end]
    for (off, _ln), chunk in zip(extents, chunks, strict=True):
        if off + len(chunk) > max_end:
            raise ValueError("thumbnail extent outside the file")
        sparse[off : off + len(chunk)] = chunk
    try:
        img = Image.open(BytesIO(sparse))
        # draft picks the embedded thumbnail when it can satisfy the size; a
        # not-yet-loaded HEIC decodes far less this way.
        img.draft(None, (size, size))
        img.load()
    except Exception as exc:
        raise ValueError("thumbnail decode failed") from exc
    if max(img.size) > size * 4:
        raise ValueError("decoded the primary image, not the thumbnail")
    return img
