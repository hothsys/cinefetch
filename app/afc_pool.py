import asyncio
import time
from contextlib import suppress

from app import logger

_pools: dict[str, "AfcPool"] = {}
_lock = asyncio.Lock()

POOL_SIZE = 8
# Log when an acquire waits this long: a wedge queues acquirers silently (#92).
SLOW_ACQUIRE_LOG_AFTER = 3
# Bound the usbmux/lockdown handshake: it has no timeout of its own, so a hung
# phone would otherwise park an acquirer forever (#92).
CONNECTION_CREATE_TIMEOUT = 15
# A waiter parked on the idle queue re-checks whether it may create a
# connection this often. Without the re-check, a discarded connection leaves
# parked waiters asleep forever, shrinking the pool until new requests arrive
# (#94).
ACQUIRE_RECHECK_INTERVAL = 5
# Closing a broken connection is best-effort: a wedged phone can hang the
# close, and the slot must count as freed regardless (#96).
TEARDOWN_TIMEOUT = 5


log = logger.get("afc_pool")


class AfcPool:
    def __init__(self, udid: str):
        self.udid = udid
        self._queue: asyncio.Queue = asyncio.Queue(maxsize=POOL_SIZE)
        self._created = 0
        self._waiters = 0
        self._holders: dict[int, tuple[str, float]] = {}

    async def _create_connection(self):
        from pymobiledevice3.lockdown import create_using_usbmux
        from pymobiledevice3.services.afc import AfcService

        lockdown = await create_using_usbmux(serial=self.udid)
        afc = AfcService(lockdown)
        await afc.__aenter__()
        return afc

    def stats(self) -> dict:
        now = time.monotonic()
        return {
            "created": self._created,
            "idle": self._queue.qsize(),
            "waiters": self._waiters,
            "holders": [
                {"label": label, "age_s": round(now - since, 1)}
                for label, since in self._holders.values()
            ],
        }

    async def acquire(self, label: str = ""):
        self._waiters += 1
        try:
            conn = await self._acquire_logged()
            self._holders[id(conn)] = (label, time.monotonic())
            return conn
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
            # Reuse an idle connection first. Opening a new one costs a full
            # usbmux/lockdown handshake, and a discard (e.g. a closed video
            # stream) leaves _created below POOL_SIZE, so checking capacity
            # first would make every later acquire pay that handshake even
            # while idle connections sit in the queue (#97).
            try:
                return self._queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
            if self._created < POOL_SIZE:
                # Reserve the slot synchronously: there is no await between the
                # check and the increment, so no two acquirers can reserve the
                # same slot. The handshake then runs outside any shared lock,
                # so one slow handshake cannot stall every other acquirer (#97).
                self._created += 1
                try:
                    return await asyncio.wait_for(
                        self._create_connection(), CONNECTION_CREATE_TIMEOUT
                    )
                except BaseException:
                    self._created -= 1
                    raise

            try:
                return await asyncio.wait_for(self._queue.get(), ACQUIRE_RECHECK_INTERVAL)
            except asyncio.TimeoutError:
                continue  # a discard may have freed create capacity; re-check

    async def release(self, afc):
        self._holders.pop(id(afc), None)
        try:
            self._queue.put_nowait(afc)
        except asyncio.QueueFull:
            with suppress(Exception):
                await asyncio.wait_for(afc.__aexit__(None, None, None), TEARDOWN_TIMEOUT)

    async def warm(self, count=None):
        n = count or POOL_SIZE
        tasks = []
        for _ in range(min(n, POOL_SIZE) - self._created):
            tasks.append(self._create_and_enqueue())
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _create_and_enqueue(self):
        # Same synchronous reserve as _acquire_once: no await between the check
        # and the increment, so warm-up creators cannot over-reserve.
        if self._created >= POOL_SIZE:
            return
        self._created += 1
        try:
            afc = await self._create_connection()
            await self.release(afc)
        except BaseException:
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
    def __init__(self, udid: str, label: str = ""):
        self.udid = udid
        self.label = label
        self.pool = None
        self.afc = None

    async def __aenter__(self):
        self.pool = await get_pool(self.udid)
        self.afc = await self.pool.acquire(self.label)
        return self.afc

    async def __aexit__(self, exc_type, *exc):
        if not self.pool or not self.afc:
            return
        self.pool._holders.pop(id(self.afc), None)
        if exc_type is not None:
            # The connection may be broken. Count the slot as freed no matter
            # how the close ends: a wedged phone can hang it forever, and the
            # close is best-effort (#96).
            self.pool._created -= 1
            try:
                await asyncio.wait_for(self.afc.__aexit__(None, None, None), TEARDOWN_TIMEOUT)
            except Exception:
                log.warning(
                    "Discarded connection close did not finish in %ss; slot freed anyway (udid=%s)",
                    TEARDOWN_TIMEOUT,
                    self.udid,
                )
        else:
            await self.pool.release(self.afc)
        self.afc = None
