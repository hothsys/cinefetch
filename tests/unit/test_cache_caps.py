"""Unit tests for the byte-capped, split thumbnail caches (issue #37).

Grid thumbnails and lightbox previews get separate in-memory caches capped by
bytes, and the disk cache splits 75/25 MB with eviction scoped per cache, so a
full preview cache never evicts grid thumbnails.
"""

import asyncio
import os
from io import BytesIO

import pytest
from PIL import Image

from app import thumbnails as t


def _jpeg_bytes(size: int = 64) -> bytes:
    # Random blocks so the JPEG does not compress to nothing.
    img = Image.frombytes("RGB", (size, size), os.urandom(size * size * 3))
    buf = BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


@pytest.fixture
def clean_caches():
    saved = (t._grid_cache.cap_bytes, t._preview_cache.cap_bytes)
    for c in (t._grid_cache, t._preview_cache):
        c.clear()
        c.nbytes = 0
    yield
    t._grid_cache.cap_bytes, t._preview_cache.cap_bytes = saved
    for c in (t._grid_cache, t._preview_cache):
        c.clear()
        c.nbytes = 0


class TestByteCache:
    def test_cap_is_bytes_not_entries(self):
        c = t._ByteCache(1000)
        for i in range(5):
            c.store(i, b"x" * 300)
        assert c.nbytes <= 1000
        assert list(c) == [2, 3, 4]  # oldest evicted first

    def test_lru_hit_protects_entry(self):
        c = t._ByteCache(700)
        c.store("a", b"a" * 300)
        c.store("b", b"b" * 300)
        assert c.lookup("a") == b"a" * 300  # touch a
        c.store("c", b"c" * 300)
        assert "b" not in c and "a" in c and "c" in c

    def test_replace_updates_byte_count(self):
        c = t._ByteCache(600)
        c.store("k", b"x" * 300)
        c.store("k", b"y" * 500)
        assert c.nbytes == 500 and len(c) == 1

    def test_oversized_entry_evicts_itself_and_terminates(self):
        c = t._ByteCache(100)
        c.store("big", b"z" * 5000)
        assert c.nbytes == 0 and len(c) == 0


class TestSplit:
    def test_routing_by_size(self):
        assert t._mem_cache(t._GRID_SIZE) is t._grid_cache
        assert t._mem_cache(64) is t._grid_cache
        assert t._mem_cache(1600) is t._preview_cache
        assert t._mem_cache(2560) is t._preview_cache

    def test_filling_preview_cache_never_evicts_grid(self, clean_caches):
        t._grid_cache.cap_bytes = 1000
        t._preview_cache.cap_bytes = 1000
        t._grid_cache.store(("g1", 128), b"g" * 300)
        t._grid_cache.store(("g2", 128), b"g" * 300)
        for i in range(10):
            t._preview_cache.store((f"p{i}", 1600), b"p" * 300)
        assert t._grid_cache.nbytes == 600  # untouched
        assert t._preview_cache.nbytes <= 1000


class TestDiskSplit:
    def test_paths_split_by_class(self):
        assert os.sep + "grid" + os.sep in t._disk_path("/x/a.jpg", 128, 2020)
        assert os.sep + "preview" + os.sep in t._disk_path("/x/a.jpg", 1600, 2020)

    def test_preview_disk_eviction_leaves_grid(self, tmp_path, monkeypatch):
        monkeypatch.setattr(t, "_DISK_CACHE_DIR", str(tmp_path))
        monkeypatch.setitem(t._DISK_CAPS, "preview", 1000)
        monkeypatch.setitem(t._DISK_CAPS, "grid", 10 * 1024 * 1024)
        t._disk_put("/x/grid.jpg", 128, b"g" * 300, 2020)
        for i in range(5):
            t._disk_put(f"/x/p{i}.jpg", 1600, b"p" * 300, 2020)
        t._enforce_disk_cap("preview")
        assert t._disk_get("/x/grid.jpg", 128, 2020) == b"g" * 300
        remaining = sum(
            os.path.getsize(os.path.join(r, f))
            for r, _d, names in os.walk(os.path.join(str(tmp_path), "preview"))
            for f in names
        )
        assert remaining <= 800  # evicts to 80% of the 1000-byte preview cap

    def test_disk_roundtrip_per_class(self, tmp_path, monkeypatch):
        monkeypatch.setattr(t, "_DISK_CACHE_DIR", str(tmp_path))
        t._disk_put("/x/a.jpg", 128, b"grid", 2020)
        t._disk_put("/x/a.jpg", 1600, b"preview", 2020)
        assert t._disk_get("/x/a.jpg", 128, 2020) == b"grid"
        assert t._disk_get("/x/a.jpg", 1600, 2020) == b"preview"


class TestEndToEnd:
    def test_get_thumbnail_split_and_caps(self, tmp_path, monkeypatch, clean_caches):
        monkeypatch.setattr(t, "_DISK_CACHE_DIR", str(tmp_path / "disk"))
        photos = []
        for i in range(6):
            p = tmp_path / f"photo{i}.jpg"
            p.write_bytes(_jpeg_bytes(400))
            photos.append(str(p))

        # Real decode through the local path: grid at 128, previews at 1600.
        grid_entry = asyncio.run(t.get_thumbnail(photos[0], 128, 2020))
        preview_entry = asyncio.run(t.get_thumbnail(photos[0], 1600, 2020))
        assert t._grid_cache.nbytes == len(grid_entry)
        assert t._preview_cache.nbytes == len(preview_entry)

        # Flood previews with a cap of two entries: grid cache is untouched.
        t._preview_cache.cap_bytes = 2 * len(preview_entry) + 1
        for p in photos[1:]:
            asyncio.run(t.get_thumbnail(p, 1600, 2020))
        assert t._preview_cache.nbytes <= t._preview_cache.cap_bytes
        assert t._grid_cache.nbytes == len(grid_entry)

        # Disk write-through lands in the split class folders.
        assert os.path.exists(t._disk_path(photos[0], 128, 2020))
        assert os.path.exists(t._disk_path(photos[0], 1600, 2020))
        assert "grid" in t._disk_path(photos[0], 128, 2020)
        assert "preview" in t._disk_path(photos[0], 1600, 2020)

        # Cache hits return the same bytes.
        assert asyncio.run(t.get_thumbnail(photos[0], 128, 2020)) == grid_entry


class TestLegacyLayout:
    def test_purge_removes_only_old_layout_jpgs(self, tmp_path, monkeypatch):
        monkeypatch.setattr(t, "_DISK_CACHE_DIR", str(tmp_path))
        for rel in (
            "2020/a.jpg",
            "2020/b.jpg",
            "unknown/c.jpg",
            "grid/2020/keep.jpg",
            "preview/unknown/keep.jpg",
            "2021/notes.txt",
            "misc/d.jpg",
        ):
            f = tmp_path / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b"x")
        assert t.purge_legacy_layout() == 3
        assert not (tmp_path / "2020").exists()
        assert not (tmp_path / "unknown").exists()
        assert (tmp_path / "grid/2020/keep.jpg").exists()
        assert (tmp_path / "preview/unknown/keep.jpg").exists()
        assert (tmp_path / "2021/notes.txt").exists()  # non-jpg kept, so folder kept
        assert (tmp_path / "misc/d.jpg").exists()

    def test_purge_ignores_symlinks_and_missing_dir(self, tmp_path, monkeypatch):
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "x.jpg").write_bytes(b"x")
        root = tmp_path / "cache"
        root.mkdir()
        (root / "2020").symlink_to(outside)
        monkeypatch.setattr(t, "_DISK_CACHE_DIR", str(root))
        assert t.purge_legacy_layout() == 0
        assert (outside / "x.jpg").exists()
        monkeypatch.setattr(t, "_DISK_CACHE_DIR", str(tmp_path / "nope"))
        assert t.purge_legacy_layout() == 0
