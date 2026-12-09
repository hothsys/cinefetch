"""Unit tests for the phone-read timeouts (#83).

A hung read must fail after a bounded time and exit its pooled block with an
exception, which is what discards the wedged connection. The WAL copy falls
back to the checkpointed database view when the phone does not answer in time.
"""

import asyncio
import sqlite3
from pathlib import Path

import pytest

from app import afc_pool, ios_device


class HungAfc:
    """AFC stub whose reads never answer, as a wedged phone connection does."""

    def __init__(self, files=None, hang_on=()):
        self.files = files or {}
        self.hang_on = hang_on

    async def get_file_contents(self, path):
        if path in self.hang_on:
            await asyncio.sleep(3600)
        if path not in self.files:
            raise FileNotFoundError(path)
        return self.files[path]

    async def fopen(self, path):
        return 1

    async def stat(self, path):
        if "stat" in self.hang_on:
            await asyncio.sleep(3600)
        return {"st_size": 100}

    async def fread(self, handle, size):
        if "read" in self.hang_on:
            await asyncio.sleep(3600)
        return b"x" * min(size, 16)

    async def fclose(self, handle):
        if "close" in self.hang_on:
            await asyncio.sleep(2)


def _ctx(afc, entered):
    class _Ctx:
        async def __aenter__(self):
            entered.append(1)
            return afc

        async def __aexit__(self, *exc):
            return False

    return _Ctx


def test_get_ios_file_times_out(monkeypatch):
    afc = HungAfc(hang_on=("read",))
    monkeypatch.setattr(afc_pool, "pooled_afc", lambda _udid, _label="": _ctx(afc, [])())
    monkeypatch.setattr(ios_device, "AFC_READ_TIMEOUT", 0.05)
    with pytest.raises(asyncio.TimeoutError):
        asyncio.run(ios_device.get_ios_file("afc://udid-1/DCIM/IMG_1.DNG", max_bytes=1024))


def test_get_ios_file_full_read_times_out(monkeypatch):
    afc = HungAfc(files={"/DCIM/IMG_1.DNG": b"x"}, hang_on=("/DCIM/IMG_1.DNG",))
    monkeypatch.setattr(afc_pool, "pooled_afc", lambda _udid, _label="": _ctx(afc, [])())
    monkeypatch.setattr(ios_device, "AFC_READ_TIMEOUT", 0.05)
    with pytest.raises(asyncio.TimeoutError):
        asyncio.run(ios_device.get_ios_file("afc://udid-1/DCIM/IMG_1.DNG"))


def _phone_db(tmp_path, trashed):
    """A small Photos.sqlite with one asset, trashed per the flag, checkpointed."""
    path = tmp_path / "Photos.sqlite"
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        "CREATE TABLE ZASSET (ZDIRECTORY TEXT, ZFILENAME TEXT, ZTRASHEDSTATE INTEGER, "
        "ZKIND INTEGER, ZKINDSUBTYPE INTEGER)"
    )
    conn.execute(
        "INSERT INTO ZASSET VALUES ('DCIM/100APPLE', 'IMG_0001.HEIC', ?, 0, 0)", (trashed,)
    )
    conn.commit()
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()
    return path


def test_wal_copy_hang_retries_without_wal(monkeypatch, tmp_path):
    """A WAL copy the phone never answers falls back to the checkpointed DB."""
    db = _phone_db(tmp_path, trashed=0)
    afc = HungAfc(
        files={"/PhotoData/Photos.sqlite": db.read_bytes()},
        hang_on=("/PhotoData/Photos.sqlite-wal",),
    )
    entered = []
    monkeypatch.setattr(afc_pool, "pooled_afc", lambda _udid, _label="": _ctx(afc, entered)())
    monkeypatch.setattr(ios_device, "PHOTO_WAL_TIMEOUT", 0.05)
    trashed, _ = asyncio.run(ios_device._query_photo_db("udid-1"))
    # Checkpointed view: the photo is not trashed yet.
    assert trashed == set()
    # First attempt hung on the WAL; the retry copied the DB only.
    assert len(entered) == 2


def test_wal_copy_still_included_normally(monkeypatch, tmp_path):
    """No regression from #76: a healthy WAL copy still rides along, so a
    just-trashed photo drops out on the first scan."""
    path = tmp_path / "Photos.sqlite"
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA wal_autocheckpoint=0")
    conn.execute(
        "CREATE TABLE ZASSET (ZDIRECTORY TEXT, ZFILENAME TEXT, ZTRASHEDSTATE INTEGER, "
        "ZKIND INTEGER, ZKINDSUBTYPE INTEGER)"
    )
    conn.execute("INSERT INTO ZASSET VALUES ('DCIM/100APPLE', 'IMG_0001.HEIC', 0, 0, 0)")
    conn.commit()
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.execute("UPDATE ZASSET SET ZTRASHEDSTATE = 1 WHERE ZFILENAME = 'IMG_0001.HEIC'")
    conn.commit()
    files = {
        "/PhotoData/Photos.sqlite": path.read_bytes(),
        "/PhotoData/Photos.sqlite-wal": Path(f"{path}-wal").read_bytes(),
    }
    afc = HungAfc(files=files)
    entered = []
    monkeypatch.setattr(afc_pool, "pooled_afc", lambda _udid, _label="": _ctx(afc, entered)())
    try:
        trashed, _ = asyncio.run(ios_device._query_photo_db("udid-1"))
    finally:
        conn.close()
    assert trashed == {"/DCIM/100APPLE/IMG_0001"}
    assert len(entered) == 1


def test_get_ios_file_size_times_out(monkeypatch):
    """#87: a hung stat in the video path must fail fast, not spin forever."""
    afc = HungAfc(hang_on=("stat",))
    monkeypatch.setattr(afc_pool, "pooled_afc", lambda _udid, _label="": _ctx(afc, [])())
    monkeypatch.setattr(ios_device, "AFC_READ_TIMEOUT", 0.05)
    with pytest.raises(asyncio.TimeoutError):
        asyncio.run(ios_device.get_ios_file_size("afc://udid-1/DCIM/IMG_1.MOV"))


def test_stream_ios_file_times_out(monkeypatch):
    """#87: a hung fread while streaming a video must fail fast and exit the
    pooled block with the error, which discards the wedged connection."""
    afc = HungAfc(hang_on=("read",))
    monkeypatch.setattr(afc_pool, "pooled_afc", lambda _udid, _label="": _ctx(afc, [])())
    monkeypatch.setattr(ios_device, "AFC_READ_TIMEOUT", 0.05)

    async def collect():
        return [chunk async for chunk in ios_device.stream_ios_file("afc://udid-1/DCIM/IMG_1.MOV")]

    with pytest.raises(asyncio.TimeoutError):
        asyncio.run(collect())


def test_hung_fclose_does_not_leak_the_slot(monkeypatch):
    """#90: a read that already has its data must still finish when the phone
    never answers fclose, and a timed-out read must reach the pooled exit
    (which discards the connection) instead of hanging in the finally."""
    import time

    afc = HungAfc(hang_on=("close",))
    monkeypatch.setattr(afc_pool, "pooled_afc", lambda _udid, _label="": _ctx(afc, [])())
    monkeypatch.setattr(ios_device, "AFC_CLOSE_TIMEOUT", 0.05)
    start = time.monotonic()
    data = asyncio.run(ios_device.get_ios_file("afc://udid-1/DCIM/IMG_1.JPG", max_bytes=8))
    assert data == b"x" * 8
    assert time.monotonic() - start < 1.5


class _ReleaseTrackingCtx:
    def __init__(self, afc, released):
        self.afc = afc
        self.released = released

    async def __aenter__(self):
        return self.afc

    async def __aexit__(self, *exc):
        self.released.append(1)
        return False


def test_stream_releases_slot_when_consumer_stops(monkeypatch):
    """#94: a paused or abandoned video holds its pooled connection while
    parked between chunks, where no read timeout applies. The producer must
    release the slot after STREAM_IDLE_TIMEOUT even though the consumer never
    asks for another chunk."""
    afc = HungAfc()  # stat says 100 bytes; fread answers in 16-byte chunks
    released = []
    monkeypatch.setattr(
        afc_pool, "pooled_afc", lambda _udid, _label="": _ReleaseTrackingCtx(afc, released)
    )
    monkeypatch.setattr(ios_device, "STREAM_IDLE_TIMEOUT", 0.05)

    async def run():
        gen = ios_device.stream_ios_file("afc://udid-1/DCIM/IMG_1.MOV")
        assert await gen.__anext__()
        # The consumer goes away and never resumes the generator.
        for _ in range(100):
            if released:
                break
            await asyncio.sleep(0.05)
        assert released, "idle stream never released its phone connection"
        await gen.aclose()

    asyncio.run(run())


def test_abandoned_streams_free_the_pool_for_the_next_view(monkeypatch):
    """#94 regression: fill the pool with abandoned video streams (closing the
    lightbox or switching years does exactly this), then the next phone
    operation must get a connection once the idle timeout fires."""
    monkeypatch.setattr(ios_device, "STREAM_IDLE_TIMEOUT", 0.05)
    pool = afc_pool.AfcPool("udid-1")

    async def fake_create(self):
        return HungAfc()

    monkeypatch.setattr(afc_pool.AfcPool, "_create_connection", fake_create)
    monkeypatch.setitem(afc_pool._pools, "udid-1", pool)

    async def run():
        gens = []
        for _ in range(afc_pool.POOL_SIZE):
            gen = ios_device.stream_ios_file("afc://udid-1/DCIM/IMG_1.MOV")
            await gen.__anext__()
            gens.append(gen)
        # The video stream cap keeps the extra streams out of the pool: only
        # VIDEO_STREAM_LIMIT connections are ever created for 8 streams, and
        # the extra streams reuse them once the idle timeout frees them.
        assert pool.stats()["created"] == ios_device.VIDEO_STREAM_LIMIT

        for _ in range(200):
            if pool.stats()["idle"] == ios_device.VIDEO_STREAM_LIMIT:
                break
            await asyncio.sleep(0.05)
        assert pool.stats()["idle"] == ios_device.VIDEO_STREAM_LIMIT

        # The next view (a year switch pulls file stats and thumbnails) works.
        assert await ios_device.get_ios_file_size("afc://udid-1/DCIM/IMG_1.MOV") == 100
        for gen in gens:
            await gen.aclose()

    try:
        asyncio.run(run())
    finally:
        afc_pool._pools.pop("udid-1", None)


def test_video_stream_cap_leaves_pool_slots_for_other_reads(monkeypatch):
    """#96: scrubbing a video can open many range streams. Past the cap, the
    extra streams wait on the video semaphore, not on the pool, so thumbnails
    and other short reads always have slots available."""
    monkeypatch.setattr(ios_device, "STREAM_IDLE_TIMEOUT", 30)
    monkeypatch.setattr(
        ios_device, "_video_stream_slots", asyncio.Semaphore(ios_device.VIDEO_STREAM_LIMIT)
    )
    pool = afc_pool.AfcPool("udid-1")

    async def fake_create(self):
        return HungAfc()

    monkeypatch.setattr(afc_pool.AfcPool, "_create_connection", fake_create)
    monkeypatch.setitem(afc_pool._pools, "udid-1", pool)

    async def run():
        gens = [
            ios_device.stream_ios_file("afc://udid-1/DCIM/IMG_1.MOV")
            for _ in range(ios_device.VIDEO_STREAM_LIMIT + 2)
        ]
        # The first streams park on the full chunk buffer, each holding its
        # pool connection and its video slot.
        for gen in gens[: ios_device.VIDEO_STREAM_LIMIT]:
            await gen.__anext__()
        # Streams past the cap wait on the video semaphore, so their first
        # chunk never arrives while the capped streams hold their slots.
        extra = [
            asyncio.create_task(gen.__anext__()) for gen in gens[ios_device.VIDEO_STREAM_LIMIT :]
        ]
        await asyncio.sleep(0.1)
        assert not any(task.done() for task in extra)
        # Only the capped number of streams hold pool slots; the rest wait
        # outside the pool, so no pool waiter is queued behind them.
        assert pool.stats()["created"] == ios_device.VIDEO_STREAM_LIMIT
        assert pool.stats()["waiters"] == 0
        # A thumbnail-style read still gets a slot right away.
        assert (
            await asyncio.wait_for(ios_device.get_ios_file_size("afc://udid-1/DCIM/IMG_1.MOV"), 1)
            == 100
        )
        for task in extra:
            task.cancel()
        await asyncio.gather(*extra, return_exceptions=True)
        for gen in gens:
            await gen.aclose()

    try:
        asyncio.run(run())
    finally:
        afc_pool._pools.pop("udid-1", None)


class TestStreamThrottle:
    """Playback wins the cable: open streams are counted so grid thumbnail
    generation can wait them out (#111)."""

    def test_returns_at_once_when_idle(self):
        asyncio.run(ios_device.wait_for_idle_streams())

    def test_waits_until_the_last_stream_closes(self):
        async def run():
            ios_device._stream_opened()
            ios_device._stream_opened()
            try:
                waiter = asyncio.create_task(ios_device.wait_for_idle_streams())
                await asyncio.sleep(0)
                assert not waiter.done()
                ios_device._stream_closed()
                await asyncio.sleep(0)
                assert not waiter.done()
                ios_device._stream_closed()
                await asyncio.wait_for(waiter, 1)
            finally:
                while ios_device._active_streams:
                    ios_device._stream_closed()

        asyncio.run(run())

    def test_stream_marks_active_until_consumed(self, monkeypatch):
        afc = HungAfc(files={"/DCIM/IMG_1.MOV": b"x"})
        monkeypatch.setattr(afc_pool, "pooled_afc", lambda _udid, _label="": _ctx(afc, [])())

        async def run():
            seen_active = []
            async for _ in ios_device.stream_ios_file("afc://udid-1/DCIM/IMG_1.MOV"):
                seen_active.append(ios_device._active_streams)
            return seen_active

        seen = asyncio.run(run())
        assert seen and all(v == 1 for v in seen)
        assert ios_device._active_streams == 0


class _RecordingAfc:
    """AFC stub that answers every read at the requested size and records it."""

    def __init__(self, size):
        self.size = size
        self.read_sizes = []

    async def stat(self, path):
        return {"st_size": self.size}

    async def fopen(self, path):
        return 1

    async def fread(self, handle, n):
        self.read_sizes.append(n)
        return b"x" * n

    async def fclose(self, handle):
        pass


def test_stream_reads_4mb_chunks(monkeypatch):
    """A stream reads 4 MB at a time, so a 9 MB file is 4 + 4 + 1 MB (#113)."""
    afc = _RecordingAfc(9 * 1024 * 1024)
    monkeypatch.setattr(afc_pool, "pooled_afc", lambda _udid, _label="": _ctx(afc, [])())

    async def run():
        total = 0
        async for chunk in ios_device.stream_ios_file("afc://udid-1/DCIM/IMG_9.MOV"):
            total += len(chunk)
        return total

    total = asyncio.run(run())
    assert total == 9 * 1024 * 1024
    mb = 1024 * 1024
    assert afc.read_sizes == [4 * mb, 4 * mb, 1 * mb]
