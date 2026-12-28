"""Unit tests for reading the iOS Photos.sqlite copy, including its WAL (#75)."""

import asyncio
import os
import shutil
import sqlite3
from pathlib import Path

import pytest

from app import ios_device


@pytest.fixture
def live_db(tmp_path):
    """A WAL-mode Photos.sqlite with one trashed photo that is not checkpointed.

    The connection stays open and autocheckpoint is off, so the trash lives only
    in the -wal file, as it does on a phone right after a delete.
    """
    path = tmp_path / "phone" / "Photos.sqlite"
    path.parent.mkdir()
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA wal_autocheckpoint=0")
    conn.execute(
        "CREATE TABLE ZASSET (ZDIRECTORY TEXT, ZFILENAME TEXT, ZTRASHEDSTATE INTEGER, "
        "ZKIND INTEGER, ZKINDSUBTYPE INTEGER)"
    )
    conn.execute("INSERT INTO ZASSET VALUES ('DCIM/100APPLE', 'IMG_0001.HEIC', 0, 0, 0)")
    conn.execute("INSERT INTO ZASSET VALUES ('DCIM/100APPLE', 'IMG_0002.HEIC', 0, 0, 2)")
    conn.commit()
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.execute("UPDATE ZASSET SET ZTRASHEDSTATE = 1 WHERE ZFILENAME = 'IMG_0001.HEIC'")
    conn.commit()
    assert os.path.getsize(f"{path}-wal") > 0
    yield path
    conn.close()


class FakeAfc:
    def __init__(self, files, fail_on=()):
        self.files = files
        self.fail_on = fail_on

    async def get_file_contents(self, path):
        if path in self.fail_on:
            raise RuntimeError("afc error")
        try:
            return self.files[path]
        except KeyError:
            raise FileNotFoundError(path) from None


def _phone_files(db_path, with_wal=True):
    files = {"/PhotoData/Photos.sqlite": db_path.read_bytes()}
    if with_wal:
        files["/PhotoData/Photos.sqlite-wal"] = Path(f"{db_path}-wal").read_bytes()
    return files


def test_main_db_alone_misses_the_uncheckpointed_trash(live_db, tmp_path):
    """The bug: the checkpointed copy still lists the trashed photo as live."""
    dest = tmp_path / "copy"
    dest.mkdir()
    shutil.copy(live_db, dest / "Photos.sqlite")
    trashed, _ = ios_device._read_photo_db(str(dest / "Photos.sqlite"))
    assert trashed == set()


def test_download_includes_wal_so_trash_is_seen(live_db, tmp_path):
    dest = tmp_path / "copy"
    dest.mkdir()
    afc = FakeAfc(_phone_files(live_db))
    db_path = asyncio.run(ios_device._download_photo_db(afc, str(dest)))
    assert os.path.exists(db_path + "-wal")
    assert not os.path.exists(db_path + "-shm")
    trashed, subtypes = ios_device._read_photo_db(db_path)
    assert trashed == {"/DCIM/100APPLE/IMG_0001"}
    assert subtypes == {"/DCIM/100APPLE/IMG_0002": "live"}


@pytest.mark.parametrize("failure", ["missing", "empty", "error"])
def test_wal_problems_fall_back_to_main_db(live_db, tmp_path, failure):
    dest = tmp_path / "copy"
    dest.mkdir()
    files = _phone_files(live_db, with_wal=failure != "missing")
    if failure == "empty":
        files["/PhotoData/Photos.sqlite-wal"] = b""
    fail_on = ("/PhotoData/Photos.sqlite-wal",) if failure == "error" else ()
    db_path = asyncio.run(ios_device._download_photo_db(FakeAfc(files, fail_on), str(dest)))
    assert not os.path.exists(db_path + "-wal")
    trashed, _ = ios_device._read_photo_db(db_path)
    assert trashed == set()


def test_missing_main_db_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        asyncio.run(ios_device._download_photo_db(FakeAfc({}), str(tmp_path)))


def test_query_photo_db_cleans_up_and_uses_wal(live_db, monkeypatch, tmp_path):
    from app import afc_pool

    seen_dirs = []
    afc = FakeAfc(_phone_files(live_db))
    real = ios_device._download_photo_db

    async def spy(a, dest_dir):
        seen_dirs.append(dest_dir)
        return await real(a, dest_dir)

    class _Ctx:
        async def __aenter__(self):
            return afc

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(afc_pool, "pooled_afc", lambda _udid, _label="": _Ctx())
    monkeypatch.setattr(ios_device, "_download_photo_db", spy)
    trashed, _ = asyncio.run(ios_device._query_photo_db("udid-1"))
    assert trashed == {"/DCIM/100APPLE/IMG_0001"}
    assert seen_dirs and not os.path.exists(seen_dirs[0])


def _unplug_phone(monkeypatch):
    """Make the Photos database unreachable; returns what would have been saved."""
    from app import afc_pool

    class _Broken:
        async def __aenter__(self):
            raise RuntimeError("phone unplugged")

        async def __aexit__(self, *exc):
            return False

    async def signature(_udid):
        return "10:1"

    saved = []
    monkeypatch.setattr(afc_pool, "pooled_afc", lambda _udid, _label="": _Broken())
    monkeypatch.setattr(ios_device, "_db_signature", signature)
    monkeypatch.setattr(ios_device, "_load_trashed_from_disk", lambda _udid: None)
    monkeypatch.setattr(ios_device, "_persist_trashed", lambda *args: saved.append(args))
    return saved


def test_failed_check_raises_and_is_not_cached(monkeypatch):
    saved = _unplug_phone(monkeypatch)

    with pytest.raises(RuntimeError):
        asyncio.run(ios_device.get_trashed_set("abc-123"))

    assert not saved
    assert "abc-123" not in ios_device._trashed_cache
    assert "abc-123" not in ios_device._trashed_sig


def test_failed_check_answers_502(monkeypatch):
    pytest.importorskip("fastapi")  # server dependency, absent in the unit CI job
    from app import main

    _unplug_phone(monkeypatch)

    response = asyncio.run(main.api_trashed("afc://abc-123/DCIM"))

    assert response.status_code == 502
