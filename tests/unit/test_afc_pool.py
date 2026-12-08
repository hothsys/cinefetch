"""Unit tests for the pool stats behind /api/debug/pool (#92)."""

import asyncio

import pytest

from app import afc_pool


def _dummy_pool(monkeypatch):
    pool = afc_pool.AfcPool("udid-1")

    async def fake_create():
        return object()

    monkeypatch.setattr(pool, "_create_connection", fake_create)
    return pool


def test_stats_track_created_idle_and_waiters(monkeypatch):
    pool = _dummy_pool(monkeypatch)

    async def run():
        conn = await pool.acquire()
        await pool.release(conn)
        return pool.stats()

    stats = asyncio.run(run())
    assert stats == {"created": 1, "idle": 1, "waiters": 0, "holders": []}


def test_stats_count_a_waiting_acquire(monkeypatch):
    pool = _dummy_pool(monkeypatch)
    monkeypatch.setattr(afc_pool, "SLOW_ACQUIRE_LOG_AFTER", 60)

    async def run():
        held = [await pool.acquire() for _ in range(afc_pool.POOL_SIZE)]
        waiter = asyncio.create_task(pool.acquire())
        await asyncio.sleep(0.05)
        assert pool.stats()["waiters"] == 1
        await pool.release(held[0])
        await waiter
        assert pool.stats()["waiters"] == 0

    asyncio.run(run())


def test_pool_stats_reports_per_device(monkeypatch):
    pool = _dummy_pool(monkeypatch)
    monkeypatch.setitem(afc_pool._pools, "udid-1", pool)
    try:
        assert afc_pool.pool_stats()["udid-1"] == {
            "created": 0,
            "idle": 0,
            "waiters": 0,
            "holders": [],
        }
    finally:
        afc_pool._pools.pop("udid-1", None)


def test_hung_connection_create_times_out_and_frees_the_lock(monkeypatch):
    pool = afc_pool.AfcPool("udid-1")
    monkeypatch.setattr(afc_pool, "CONNECTION_CREATE_TIMEOUT", 0.05)

    async def hanging_create():
        await asyncio.sleep(3600)

    monkeypatch.setattr(pool, "_create_connection", hanging_create)

    async def run():
        with pytest.raises(asyncio.TimeoutError):
            await pool.acquire()
        assert pool.stats() == {"created": 0, "idle": 0, "waiters": 0, "holders": []}

        # The create lock was released: a healthy create acquires right away.
        async def fake_create():
            return object()

        monkeypatch.setattr(pool, "_create_connection", fake_create)
        await pool.acquire()
        assert pool.stats()["created"] == 1

    asyncio.run(run())


def test_waiter_wakes_to_replace_a_discarded_connection(monkeypatch):
    """#94: when a broken connection is discarded, create capacity frees up but
    nothing goes back on the idle queue. A waiter parked on the queue must
    re-check and create a replacement instead of sleeping forever."""
    pool = _dummy_pool(monkeypatch)
    monkeypatch.setattr(afc_pool, "ACQUIRE_RECHECK_INTERVAL", 0.05)

    async def run():
        for _ in range(afc_pool.POOL_SIZE):
            await pool.acquire()
        waiter = asyncio.create_task(pool.acquire())
        await asyncio.sleep(0.1)
        assert pool.stats()["waiters"] == 1

        # A discard: the connection is gone and the count drops, but nothing
        # is put back on the idle queue.
        pool._created -= 1
        await asyncio.wait_for(waiter, 1)
        assert pool.stats()["created"] == afc_pool.POOL_SIZE

    asyncio.run(run())


def test_discard_frees_the_slot_even_when_close_hangs(monkeypatch):
    """#96: a wedged phone can hang the close of a discarded connection. The
    slot must count as freed regardless, and the close must be bounded."""
    pool = afc_pool.AfcPool("udid-1")
    monkeypatch.setattr(afc_pool, "TEARDOWN_TIMEOUT", 0.05)
    monkeypatch.setitem(afc_pool._pools, "udid-1", pool)

    class HungCloseAfc:
        async def __aexit__(self, *a):
            await asyncio.sleep(3600)

    async def fake_create():
        return HungCloseAfc()

    monkeypatch.setattr(pool, "_create_connection", fake_create)

    async def run():
        with pytest.raises(RuntimeError):
            async with afc_pool.pooled_afc("udid-1"):
                raise RuntimeError("read failed")
        # The slot was freed despite the hung close, and quickly.
        assert pool.stats()["created"] == 0
        assert pool.stats()["holders"] == []
        # A fresh acquire creates a replacement right away.
        async with afc_pool.pooled_afc("udid-1"):
            pass
        assert pool.stats()["created"] == 1

    try:
        asyncio.run(run())
    finally:
        afc_pool._pools.pop("udid-1", None)


def test_stats_report_holder_label_and_age(monkeypatch):
    """#96: /api/debug/pool names what holds each checked-out slot."""
    pool = _dummy_pool(monkeypatch)

    async def run():
        conn = await pool.acquire("stream afc://udid-1/DCIM/IMG_1.MOV")
        holders = pool.stats()["holders"]
        assert len(holders) == 1
        assert holders[0]["label"] == "stream afc://udid-1/DCIM/IMG_1.MOV"
        assert holders[0]["age_s"] >= 0
        await pool.release(conn)
        assert pool.stats()["holders"] == []

    asyncio.run(run())


def test_acquire_reuses_idle_before_creating(monkeypatch):
    """#97: a discard leaves _created below POOL_SIZE; acquires must reuse idle
    connections instead of paying a fresh handshake each time."""
    pool = _dummy_pool(monkeypatch)
    creates = 0

    async def counting_create():
        nonlocal creates
        creates += 1
        return object()

    monkeypatch.setattr(pool, "_create_connection", counting_create)

    async def run():
        first = await pool.acquire()
        await pool.release(first)
        second = await pool.acquire()
        assert second is first
        assert creates == 1

    asyncio.run(run())


def test_hung_create_does_not_block_idle_acquire(monkeypatch):
    """#97: the handshake runs outside any shared lock, so one hung handshake
    cannot stall an acquire that an idle connection can serve."""
    pool = _dummy_pool(monkeypatch)

    async def hanging_create():
        await asyncio.sleep(3600)

    async def run():
        held = await pool.acquire()  # creates the one good connection
        monkeypatch.setattr(pool, "_create_connection", hanging_create)
        stuck = asyncio.create_task(pool.acquire())  # reserves a slot, hangs in the handshake
        await asyncio.sleep(0.05)
        await pool.release(held)
        conn = await asyncio.wait_for(pool.acquire(), 1)  # served by the idle connection
        await pool.release(conn)
        stuck.cancel()
        with pytest.raises(asyncio.CancelledError):
            await stuck
        await asyncio.sleep(0.05)  # let the inner acquire task finish its rollback
        assert pool.stats()["created"] == 1  # the stuck reserve rolled back

    asyncio.run(run())
