import asyncio
import plistlib
import subprocess
import sys
import types

import pytest

from app import config, volumes

NAMES = ["Google Chrome", "LOCKED_CARD", "Scratch Image"]


@pytest.fixture
def mounts(tmp_path, monkeypatch):
    for name in NAMES:
        (tmp_path / name).mkdir()
    monkeypatch.setenv(config.VOLUMES_DIR_ENV, str(tmp_path))
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(volumes, "_image_cache", None)

    async def no_phones():
        return []

    fake = types.ModuleType("app.ios_device")
    fake.list_ios_devices = no_phones
    monkeypatch.setitem(sys.modules, "app.ios_device", fake)
    return tmp_path


def hdiutil(monkeypatch, result):
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        if isinstance(result, Exception):
            raise result
        return subprocess.CompletedProcess(cmd, 0, stdout=result)

    monkeypatch.setattr(subprocess, "run", run)
    return calls


def image(path, writeable):
    return {"writeable": writeable, "system-entities": [{}, {"mount-point": str(path)}]}


def listed():
    return [v.name for v in asyncio.run(volumes.list_volumes())]


def test_hides_read_only_disk_images_only(mounts, monkeypatch):
    info = {
        "images": [
            image(mounts / "Google Chrome", False),
            image(mounts / "Scratch Image", True),
        ]
    }
    calls = hdiutil(monkeypatch, plistlib.dumps(info))
    # LOCKED_CARD is not a disk image, so it stays even if it is read-only.
    assert listed() == ["LOCKED_CARD", "Scratch Image"]
    assert listed() == ["LOCKED_CARD", "Scratch Image"]
    assert len(calls) == 1


@pytest.mark.parametrize(
    "failure",
    [FileNotFoundError(), subprocess.TimeoutExpired("hdiutil", 5), b"not a plist"],
)
def test_lists_everything_when_hdiutil_fails(mounts, monkeypatch, failure):
    calls = hdiutil(monkeypatch, failure)
    assert listed() == NAMES
    assert listed() == NAMES
    assert len(calls) == 1
    # A mount change asks again.
    (mounts / "New Card").mkdir()
    listed()
    assert len(calls) == 2


def test_does_not_call_hdiutil_off_macos(mounts, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    calls = hdiutil(monkeypatch, AssertionError("must not run"))
    assert listed() == NAMES
    assert calls == []
