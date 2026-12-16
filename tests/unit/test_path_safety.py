"""Defensive tests for the path-safety hardening tracked in issue #144.

Covers the confirmed CodeQL py/path-injection flows: AFC device ids used in
cache paths, and import destinations joined onto the user-chosen output folder.
"""

import os

import pytest

from app.importer import _destination, compute_filename
from app.ios_device import _trashed_cache_path, parse_afc_path


class TestParseAfcPath:
    def test_accepts_40_char_hex_udid(self):
        udid, device_path = parse_afc_path("afc://" + "a1b2c3d4" * 5 + "/DCIM/100APPLE")
        assert udid == "a1b2c3d4" * 5
        assert device_path == "/DCIM/100APPLE"

    def test_accepts_dashed_udid(self):
        udid, _ = parse_afc_path("afc://00008101-001A2B3C001E802A/DCIM")
        assert udid == "00008101-001A2B3C001E802A"

    @pytest.mark.parametrize(
        "path",
        [
            "afc://../../etc/passwd/DCIM",  # traversal into the cache dir
            "afc://..%2f..%2fetc/DCIM",  # encoded dots are still not hex/dash
            "afc:///DCIM",  # empty device id
            "afc://" + "e" * 65 + "/DCIM",  # unreasonably long
            "afc://has space in id/DCIM",
            "afc://back\\slash/DCIM",
        ],
    )
    def test_rejects_crafted_device_ids(self, path):
        with pytest.raises(ValueError):
            parse_afc_path(path)


class TestTrashedCachePath:
    def test_stays_inside_cache_dir(self):
        path = _trashed_cache_path("00008101-001A2B3C001E802A")
        from app import paths

        assert os.path.dirname(path) == paths.cache_dir()
        assert os.path.basename(path) == "trashed_00008101-001A2B3C001E802A.json"


class TestComputeFilenameSafety:
    def test_traversal_pattern_is_flattened(self):
        name = compute_filename("/sd/IMG_1234.JPG", "../../{original}", None, None, 1, 1)
        assert name == ".._.._IMG_1234.JPG"
        assert os.sep not in name

    def test_bare_dot_names_become_placeholder(self):
        assert compute_filename("/sd/IMG_1234.JPG", "..", None, None, 1, 1) == "_.JPG"
        assert compute_filename("/sd/IMG_1234.JPG", ".", None, None, 1, 1) == "_.JPG"

    def test_no_pattern_basename_guard(self):
        assert compute_filename("..", None, None, None, 1, 1) == "_"


class TestDestination:
    def test_normal_name_is_direct_child(self, tmp_path):
        dest = _destination(str(tmp_path), "IMG_1234.JPG")
        assert os.path.dirname(os.path.realpath(dest)) == os.path.realpath(str(tmp_path))

    @pytest.mark.parametrize("name", ["..", ".", "", "../escape.jpg", "a/b.jpg"])
    def test_escape_names_raise(self, tmp_path, name):
        with pytest.raises(ValueError):
            _destination(str(tmp_path), name)
