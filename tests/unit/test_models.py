"""Unit tests for file-type classification."""

from app.models import classify_file_type


class TestClassifyFileType:
    def test_raw_extensions(self):
        for ext in (".arw", ".nef", ".cr2", ".cr3", ".dng", ".raf", ".orf", ".rw2"):
            assert classify_file_type(ext) == "raw", ext

    def test_standard_extensions(self):
        for ext in (".jpg", ".jpeg", ".png", ".heic", ".heif", ".tiff", ".tif"):
            assert classify_file_type(ext) == "standard", ext

    def test_video_extensions(self):
        for ext in (".mov", ".mp4", ".mts", ".avi"):
            assert classify_file_type(ext) == "video", ext

    def test_case_insensitive(self):
        assert classify_file_type(".JPG") == "standard"
        assert classify_file_type(".Arw") == "raw"
        assert classify_file_type(".MOV") == "video"

    def test_unknown_returns_none(self):
        assert classify_file_type(".xyz") is None
        assert classify_file_type(".txt") is None

    def test_empty_returns_none(self):
        assert classify_file_type("") is None

    def test_extension_without_dot_returns_none(self):
        # The sets store dotted extensions; a bare name is not a match.
        assert classify_file_type("jpg") is None
