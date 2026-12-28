"""Filesystem scans only offer visible media from the selected card or folder."""

import asyncio
import os
from pathlib import Path

from app import scanner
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


def test_unreadable_folders_and_files_are_counted_but_pruned_ones_are_not(tmp_path, monkeypatch):
    for relative in ("ok.jpg", "broken.jpg", "locked/inside.jpg", ".Trashes/a.jpg", ".hidden.jpg"):
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"scan fixture")
    real_scandir, real_stat = os.scandir, os.stat

    # Fail by name rather than chmod, which does nothing when tests run as root
    def fake_scandir(path):
        if str(path).endswith("locked"):
            raise PermissionError(path)
        return real_scandir(path)

    def fake_stat(path, *args, **kwargs):
        if str(path).endswith("broken.jpg"):
            raise OSError(path)
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(scanner.os, "scandir", fake_scandir)
    monkeypatch.setattr(scanner.os, "stat", fake_stat)
    skipped = {"folders": 0, "files": 0}

    async def collect():
        return [e.filename async for b in scan_volume(str(tmp_path), skipped) for e in b]

    assert asyncio.run(collect()) == ["ok.jpg"]
    assert skipped == {"folders": 1, "files": 1}


def test_linked_folders_are_counted_once_and_not_followed(tmp_path):
    card, elsewhere = tmp_path / "card", tmp_path / "elsewhere"
    (elsewhere / "nested").mkdir(parents=True)
    (elsewhere / "nested" / "b.mp4").write_bytes(b"scan fixture")
    (card / "DCIM").mkdir(parents=True)
    (card / "DCIM" / "a.mp4").write_bytes(b"scan fixture")
    for name in ("shortcut", ".hidden", "$RECYCLE.BIN"):
        (card / "DCIM" / name).symlink_to(elsewhere, target_is_directory=True)
    skipped = {"folders": 0, "files": 0}

    async def collect():
        return [e.filename async for b in scan_volume(str(card), skipped) for e in b]

    assert asyncio.run(collect()) == ["a.mp4"]
    assert skipped == {"folders": 0, "files": 0, "linked": 1}
