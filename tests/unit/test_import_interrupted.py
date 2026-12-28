"""An import that stops mid-copy leaves nothing incomplete under the final name."""

import asyncio
import errno
import subprocess
import sys
from pathlib import Path

import pytest

from app import importer
from app.models import ImportRequest

_PHONE = "afc://udid-1/DCIM/100APPLE/IMG_0001.MOV"


def _run(source, output):
    request = ImportRequest(files=[source], output_dir=str(output))
    return asyncio.run(importer.import_files(request, asyncio.Queue(), asyncio.Event()))


def _visible(output):
    return sorted(p.name for p in output.iterdir() if not p.name.startswith("."))


@pytest.fixture(params=["card", "phone"])
def media(request, tmp_path, monkeypatch):
    """(source, copy that works, copy that is cancelled halfway, patch target)."""
    if request.param == "card":
        source = tmp_path / "IMG_0001.MOV"
        source.write_bytes(b"x" * 40)

        def whole(_path, destination):
            Path(destination).write_bytes(b"x" * 40)

        def half(_path, destination):
            Path(destination).write_bytes(b"x" * 20)
            raise asyncio.CancelledError

        return str(source), whole, half, "app.importer.shutil.copy2"

    async def no_sidecars(_source):
        return []

    async def whole(_path, destination):
        Path(destination).write_bytes(b"x" * 40)

    async def half(_path, destination):
        Path(destination).write_bytes(b"x" * 20)
        raise asyncio.CancelledError

    monkeypatch.setattr(importer, "_find_sidecars", no_sidecars)
    return _PHONE, whole, half, "app.ios_device.copy_ios_file"


def test_cancelled_copy_leaves_nothing_behind(media, tmp_path, monkeypatch):
    source, whole, half, target = media
    output = tmp_path / "output"
    monkeypatch.setattr(target, half)
    with pytest.raises(asyncio.CancelledError):
        _run(source, output)
    assert list(output.iterdir()) == []

    monkeypatch.setattr(target, whole)
    assert _run(source, output).succeeded == 1
    assert _visible(output) == ["IMG_0001.MOV"]
    assert (output / "IMG_0001.MOV").read_bytes() == b"x" * 40


def test_existing_file_appearing_during_the_copy_is_kept(media, tmp_path, monkeypatch):
    source, whole, _half, target = media
    output = tmp_path / "output"
    final = output / "IMG_0001.MOV"

    if asyncio.iscoroutinefunction(whole):

        async def late(path, destination):
            final.write_bytes(b"someone else")
            await whole(path, destination)

    else:

        def late(path, destination):
            final.write_bytes(b"someone else")
            whole(path, destination)

    monkeypatch.setattr(target, late)
    result = _run(source, output)
    assert result.succeeded == 0 and result.errors
    assert final.read_bytes() == b"someone else"
    assert list(output.iterdir()) == [final]


_KILLED = """
import asyncio, os, signal, sys
from pathlib import Path
from app import importer
from app.models import ImportRequest

def half(_source, destination):
    Path(destination).write_bytes(b"x" * 20)
    os.kill(os.getpid(), signal.SIGKILL)

importer.shutil.copy2 = half
request = ImportRequest(files=[sys.argv[1]], output_dir=sys.argv[2])
asyncio.run(importer.import_files(request, asyncio.Queue(), asyncio.Event()))
"""


def test_reimport_after_a_killed_app_gets_the_expected_name(tmp_path):
    source = tmp_path / "IMG_0001.MOV"
    source.write_bytes(b"x" * 40)
    output = tmp_path / "output"
    child = subprocess.run(
        [sys.executable, "-c", _KILLED, str(source), str(output)],
        cwd=Path(__file__).resolve().parents[2],
        timeout=30,
    )
    assert child.returncode != 0
    assert _visible(output) == []

    assert _run(str(source), output).succeeded == 1
    assert _visible(output) == ["IMG_0001.MOV"]
    assert (output / "IMG_0001.MOV").read_bytes() == b"x" * 40


def test_disk_without_file_locks_still_imports_and_cleans_up(tmp_path, monkeypatch):
    def unsupported(_fd, _operation):
        raise OSError(errno.ENOTSUP, "Operation not supported")

    monkeypatch.setattr(importer.fcntl, "flock", unsupported)
    source = tmp_path / "IMG_0001.MOV"
    source.write_bytes(b"x" * 40)
    output = tmp_path / "output"
    assert _run(str(source), output).succeeded == 1
    assert [p.name for p in output.iterdir()] == ["IMG_0001.MOV"]
