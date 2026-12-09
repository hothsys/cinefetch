"""Unit tests for handing a video to QuickTime Player as a stream."""

import subprocess

import pytest

from app import config, quicktime


class TestStreamUrl:
    def test_points_at_the_local_file_stream(self):
        url = quicktime.stream_url("/Volumes/Card/DCIM/IMG_1.MOV")
        assert url.startswith(f"http://{config.HOST}:{config.PORT}/api/file?path=")

    def test_path_is_fully_encoded(self):
        url = quicktime.stream_url("afc:///DCIM/100APPLE/IMG 1&2.MOV")
        assert url.endswith("path=afc%3A%2F%2F%2FDCIM%2F100APPLE%2FIMG%201%262.MOV")


class TestIsAvailable:
    def test_available_on_macos_with_the_app(self, monkeypatch):
        monkeypatch.setattr(quicktime.sys, "platform", "darwin")
        monkeypatch.setattr(quicktime.os.path, "isdir", lambda p: True)
        assert quicktime.is_available() is True

    def test_available_when_only_the_system_app_exists(self, monkeypatch):
        monkeypatch.setattr(quicktime.sys, "platform", "darwin")
        monkeypatch.setattr(quicktime.os.path, "isdir", lambda p: p.startswith("/System/"))
        assert quicktime.is_available() is True

    def test_unavailable_off_macos(self, monkeypatch):
        monkeypatch.setattr(quicktime.sys, "platform", "linux")
        monkeypatch.setattr(quicktime.os.path, "isdir", lambda p: True)
        assert quicktime.is_available() is False

    def test_unavailable_when_the_app_is_missing(self, monkeypatch):
        monkeypatch.setattr(quicktime.sys, "platform", "darwin")
        monkeypatch.setattr(quicktime.os.path, "isdir", lambda p: False)
        assert quicktime.is_available() is False


class TestOpenStream:
    def test_passes_the_url_as_a_script_argument(self, monkeypatch):
        seen = {}

        def fake_run(cmd, **kwargs):
            seen["cmd"] = cmd
            return subprocess.CompletedProcess(cmd, 0, "", "")

        monkeypatch.setattr(quicktime.subprocess, "run", fake_run)
        quicktime.open_stream("/Volumes/Card/a b.MOV")
        assert seen["cmd"][0] == "osascript"
        assert seen["cmd"][-1] == quicktime.stream_url("/Volumes/Card/a b.MOV")
        assert not any("a%20b" in part for part in seen["cmd"][1:-1])

    def test_failure_raises_with_the_error_text(self, monkeypatch):
        monkeypatch.setattr(
            quicktime.subprocess,
            "run",
            lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "no QuickTime\n"),
        )
        with pytest.raises(RuntimeError, match="no QuickTime"):
            quicktime.open_stream("/x.MOV")

    def test_missing_osascript_raises(self, monkeypatch):
        def boom(cmd, **kw):
            raise FileNotFoundError("osascript")

        monkeypatch.setattr(quicktime.subprocess, "run", boom)
        with pytest.raises(RuntimeError, match="Could not run QuickTime Player"):
            quicktime.open_stream("/x.MOV")
