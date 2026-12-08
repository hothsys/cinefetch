import asyncio
from contextlib import suppress

from app import logger

_pools: dict[str, "AfcPool"] = {}
_lock = asyncio.Lock()

POOL_SIZE = 8
# Log when an acquire waits this long: a wedge queues acquirers silently (#92).
SLOW_ACQUIRE_LOG_AFTER = 3
# Bound the usbmux/lockdown handshake: it has no timeout of its own, and it
# runs under the create lock, so a hung phone would otherwise deadlock every
# future acquire (#92).
CONNECTION_CREATE_TIMEOUT = 15
# A waiter parked on the idle queue re-checks whether it may create a
# connection this often. Without the re-check, a discarded connection leaves
# parked waiters asleep forever, shrinking the pool until new requests arrive
# (#94).
ACQUIRE_RECHECK_INTERVAL = 5

log = logger.get("afc_pool")


class AfcPool:
    def __init__(self, udid: str):
        self.udid = udid
        self._queue: asyncio.Queue = asyncio.Queue(maxsize=POOL_SIZE)
        self._created = 0
        self._create_lock = asyncio.Lock()
        self._waiters = 0

    async def _create_connection(self):
        from pymobiledevice3.lockdown import create_using_usbmux
        from pymobiledevice3.services.afc import AfcService

        lockdown = await create_using_usbmux(serial=self.udid)
        afc = AfcService(lockdown)
        await afc.__aenter__()
        return afc

    def stats(self) -> dict:
        return {
            "created": self._created,
            "idle": self._queue.qsize(),
            "waiters": self._waiters,
        }

    async def acquire(self):
        self._waiters += 1
        try:
            return await self._acquire_logged()
        finally:
            self._waiters -= 1

    async def _acquire_logged(self):
        task = asyncio.create_task(self._acquire_once())
        try:
            done, _ = await asyncio.wait({task}, timeout=SLOW_ACQUIRE_LOG_AFTER)
            if not done:
                log.warning(
                    "AFC pool acquire waiting >%ss (udid=%s created=%d idle=%d waiters=%d)",
                    SLOW_ACQUIRE_LOG_AFTER,
                    self.udid,
                    self._created,
                    self._queue.qsize(),
                    self._waiters,
                )
            return await task
        except BaseException:
            if not task.done():
                task.cancel()
            raise

    async def _acquire_once(self):
        while True:
            async with self._create_lock:
                if self._created < POOL_SIZE:
                    self._created += 1
                    try:
                        return await asyncio.wait_for(
                            self._create_connection(), CONNECTION_CREATE_TIMEOUT
                        )
                    except Exception:
                        self._created -= 1
                        raise

            try:
                return await asyncio.wait_for(self._queue.get(), ACQUIRE_RECHECK_INTERVAL)
            except asyncio.TimeoutError:
                continue  # a discard may have freed create capacity; re-check

    async def release(self, afc):
        try:
            self._queue.put_nowait(afc)
        except asyncio.QueueFull:
            with suppress(Exception):
                await afc.__aexit__(None, None, None)

    async def warm(self, count=None):
        n = count or POOL_SIZE
        tasks = []
        for _ in range(min(n, POOL_SIZE) - self._created):
            tasks.append(self._create_and_enqueue())
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _create_and_enqueue(self):
        async with self._create_lock:
            if self._created >= POOL_SIZE:
                return
            self._created += 1
        try:
            afc = await self._create_connection()
            await self.release(afc)
        except Exception:
            async with self._create_lock:
                self._created -= 1


def pool_stats() -> dict:
    """Per-device pool snapshot for /api/debug/pool (#92)."""
    return {udid: pool.stats() for udid, pool in _pools.items()}


async def get_pool(udid: str) -> AfcPool:
    async with _lock:
        if udid not in _pools:
            _pools[udid] = AfcPool(udid)
        return _pools[udid]


class pooled_afc:
    def __init__(self, udid: str):
        self.udid = udid
        self.pool = None
        self.afc = None

    async def __aenter__(self):
        self.pool = await get_pool(self.udid)
        self.afc = await self.pool.acquire()
        return self.afc

    async def __aexit__(self, exc_type, *exc):
        if not self.pool or not self.afc:
            return
        if exc_type is not None:
            # Connection may be broken, so discard it and decrement count
            with suppress(Exception):
                await self.afc.__aexit__(None, None, None)
            async with self.pool._create_lock:
                self.pool._created -= 1
        else:
            await self.pool.release(self.afc)
        self.afc = None
