"""Unit tests for the pool stats behind /api/debug/pool (#92)."""

import asyncio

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
    assert stats == {"created": 1, "idle": 1, "waiters": 0}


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
        assert afc_pool.pool_stats()["udid-1"] == {"created": 0, "idle": 0, "waiters": 0}
    finally:
        afc_pool._pools.pop("udid-1", None)
