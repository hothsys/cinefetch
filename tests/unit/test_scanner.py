"""Filesystem scans only offer visible media from the selected card or folder."""

import asyncio
from pathlib import Path

from app.scanner import scan_volume


def test_scan_skips_deleted_and_hidden_entries_but_keeps_visible_media(tmp_path):
    for relative in (
        "visible.jpg",
        "._visible.jpg",
        ".hidden.JPG",
        ".Trashes/501/deleted.jpg",
        "$Recycle.Bin/sid/deleted.jpg",
        "RECYCLER/old.jpg",
        "RECYCLED/old.JPG",
        "DCIM/.Spotlight-V100/preview.jpg",
        "DCIM/.hidden/secret.jpg",
        "DCIM/notes.txt",
        "DCIM/second.MOV",
        "Keep-Recycle.Bin/third.jpg",
    ):
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"scan fixture")

    async def collect():
        return [
            str(Path(entry.path).relative_to(tmp_path))
            async for batch in scan_volume(str(tmp_path))
            for entry in batch
        ]

    assert asyncio.run(collect()) == [
        "visible.jpg",
        "DCIM/second.MOV",
        "Keep-Recycle.Bin/third.jpg",
    ]
