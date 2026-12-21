"""Whole-job filename reservations, including jobs in different processes."""

import asyncio
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app import importer
from app.models import ImportRequest

_WORKER = """
import asyncio
import sys
from pathlib import Path
from app import importer
from app.models import ImportRequest

source, output, flag, peer = map(Path, sys.argv[1:])
copy = importer._copy_one

async def wait_for_peer(path, destination):
    if path == str(source):
        flag.touch()
        async with asyncio.timeout(6):
            while not peer.exists():
                await asyncio.sleep(0.01)
    return await copy(path, destination)

importer._copy_one = wait_for_peer
async def run():
    result = await importer.import_files(
        ImportRequest(files=[str(source)], output_dir=str(output)),
        asyncio.Queue(), asyncio.Event(),
    )
    assert result.succeeded == 1 and not result.errors, result

asyncio.run(run())
"""


def test_two_processes_keep_both_photos_and_sidecars(tmp_path):
    output = tmp_path / "output"
    flags = [tmp_path / "copying-first", tmp_path / "copying-second"]
    sources = []
    for label in ("first", "second"):
        folder = tmp_path / label
        folder.mkdir()
        source = folder / "photo.JPG"
        source.write_bytes(label.encode())
        source.with_suffix(".XMP").write_bytes(f"meta-{label}".encode())
        sources.append(source)
    children = []
    try:
        for i, source in enumerate(sources):
            children.append(
                subprocess.Popen(
                    [
                        sys.executable,
                        "-c",
                        _WORKER,
                        str(source),
                        str(output),
                        str(flags[i]),
                        str(flags[1 - i]),
                    ],
                    cwd=Path(__file__).resolve().parents[2],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                )
            )
        for child in children:
            detail, _ = child.communicate(timeout=12)
            assert child.returncode == 0, detail
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
                child.wait()
    media = sorted(path.name for path in output.glob("*.JPG"))
    assert media == ["photo.JPG", "photo_1.JPG"]
    for name in media:
        path = output / name
        assert path.with_suffix(".XMP").read_bytes() == b"meta-" + path.read_bytes()
    assert {(output / name).read_bytes() for name in media} == {b"first", b"second"}
    assert len(os.listdir(output)) == 4


def test_collision_lookup_rejects_non_leaf_names(tmp_path):
    with pytest.raises(ValueError, match="single filename"):
        importer._resolve_collision(str(tmp_path), "subfolder/photo.JPG", set())


def test_dangling_destination_symlink_occupies_its_name(tmp_path):
    output = tmp_path / "output"
    output.mkdir()
    target = tmp_path / "missing.JPG"
    link = output / "photo.JPG"
    link.symlink_to(target)
    source = tmp_path / "photo.JPG"
    source.write_bytes(b"photo")
    request = ImportRequest(files=[str(source)], output_dir=str(output))

    async def run():
        return await importer.import_files(request, asyncio.Queue(), asyncio.Event())

    assert asyncio.run(run()).succeeded == 1
    assert link.is_symlink() and not target.exists()
    assert (output / "photo_1.JPG").read_bytes() == b"photo"


def test_failed_copy_releases_the_original_name(tmp_path, monkeypatch):
    source = tmp_path / "photo.JPG"
    source.write_bytes(b"photo")
    output = tmp_path / "output"
    request = ImportRequest(files=[str(source)], output_dir=str(output))
    real_copy = importer.shutil.copy2

    def partial_copy(path, destination):
        Path(destination).write_bytes(b"partial")
        raise OSError("copy failed")

    async def run():
        monkeypatch.setattr(importer.shutil, "copy2", partial_copy)
        failed = await importer.import_files(request, asyncio.Queue(), asyncio.Event())
        assert failed.succeeded == 0 and failed.errors
        assert list(output.iterdir()) == []
        monkeypatch.setattr(importer.shutil, "copy2", real_copy)
        retried = await importer.import_files(request, asyncio.Queue(), asyncio.Event())
        assert retried.succeeded == 1 and not retried.errors

    asyncio.run(run())
    assert [path.name for path in output.iterdir()] == ["photo.JPG"]
    assert (output / "photo.JPG").read_bytes() == b"photo"
