import asyncio
import os
from collections.abc import AsyncGenerator

from app import config
from app.models import VolumeInfo

DEFAULT_VOLUMES_PATH = "/Volumes"
SYSTEM_VOLUMES = {"Macintosh HD", "Macintosh HD - Data", "Recovery"}


def _volumes_path() -> str:
    # The test harness points this at a fixture folder; on a Mac it stays /Volumes.
    return os.environ.get(config.VOLUMES_DIR_ENV, DEFAULT_VOLUMES_PATH)


async def list_volumes() -> list[VolumeInfo]:
    def _scan_local():
        volumes = []
        root = _volumes_path()
        try:
            entries = os.scandir(root)
        except OSError:
            return volumes
        for entry in entries:
            if entry.name in SYSTEM_VOLUMES:
                continue
            if entry.name.startswith("."):
                continue
            full_path = os.path.join(root, entry.name)
            if os.path.islink(full_path) and os.path.realpath(full_path) == "/":
                continue
            try:
                stat = os.statvfs(full_path)
                size_bytes = stat.f_blocks * stat.f_frsize
                free_bytes = stat.f_bavail * stat.f_frsize
            except OSError:
                size_bytes = None
                free_bytes = None
            volumes.append(
                VolumeInfo(
                    name=entry.name,
                    path=full_path,
                    size_bytes=size_bytes,
                    free_bytes=free_bytes,
                )
            )
        volumes.sort(key=lambda v: v.name)
        return volumes

    local = await asyncio.to_thread(_scan_local)

    from app.ios_device import list_ios_devices

    try:
        ios = await list_ios_devices()
    except Exception:
        ios = []

    return local + ios


async def volume_events() -> AsyncGenerator[list[VolumeInfo], None]:
    known = set()
    while True:
        volumes = await list_volumes()
        current = {v.path for v in volumes}
        if current != known:
            known = current
            yield volumes
        await asyncio.sleep(2)
