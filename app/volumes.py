import asyncio
import os
import plistlib
import subprocess
import sys
from collections.abc import AsyncGenerator

from app import config
from app.models import VolumeInfo

DEFAULT_VOLUMES_PATH = "/Volumes"
SYSTEM_VOLUMES = {"Macintosh HD", "Macintosh HD - Data", "Recovery"}


# Last answer from hdiutil, keyed by what was mounted when we asked. The volume
# stream polls every 2 s and the answer only changes when the mounts do.
_image_cache: tuple[tuple, set[str]] | None = None


def _installer_mounts(entries: list[os.DirEntry]) -> set[str]:
    """Mount points of read-only disk images, such as an app's installer .dmg.

    Asks macOS rather than filtering on read-only alone, so a locked camera card
    stays listed. Returns nothing off macOS or when hdiutil cannot answer.
    """
    global _image_cache
    if sys.platform != "darwin":
        return set()
    try:
        key = tuple(sorted((e.name, e.stat().st_dev) for e in entries))
    except OSError:
        return set()
    if _image_cache and _image_cache[0] == key:
        return _image_cache[1]
    try:
        out = subprocess.run(
            ["/usr/bin/hdiutil", "info", "-plist"], capture_output=True, check=True, timeout=5
        ).stdout
        mounts = {
            os.path.realpath(entity["mount-point"])
            for image in plistlib.loads(out).get("images", [])
            if image.get("writeable") is False
            for entity in image.get("system-entities", [])
            if entity.get("mount-point")
        }
    except Exception:
        # Showing an installer volume is better than losing the whole list. The
        # empty answer is cached too, so a slow hdiutil is not retried every poll.
        mounts = set()
    _image_cache = (key, mounts)
    return mounts


def _volumes_path() -> str:
    # The test harness points this at a fixture folder; on a Mac it stays /Volumes.
    return os.environ.get(config.VOLUMES_DIR_ENV, DEFAULT_VOLUMES_PATH)


async def list_volumes() -> list[VolumeInfo]:
    def _scan_local():
        volumes = []
        root = _volumes_path()
        try:
            entries = list(os.scandir(root))
        except OSError:
            return volumes
        installers = _installer_mounts(entries)
        for entry in entries:
            if entry.name in SYSTEM_VOLUMES:
                continue
            if entry.name.startswith("."):
                continue
            full_path = os.path.join(root, entry.name)
            if os.path.islink(full_path) and os.path.realpath(full_path) == "/":
                continue
            if os.path.realpath(full_path) in installers:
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
