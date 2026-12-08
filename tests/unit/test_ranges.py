"""Unit tests for Range parsing and ranged streaming of device files."""

import asyncio
import contextlib

import pytest

from app import afc_pool, ios_device
from app.ranges import RangeNotSatisfiable, parse_range


class TestParseRange:
    def test_no_header_means_whole_file(self):
        assert parse_range(None, 1000) is None
        assert parse_range("", 1000) is None

    def test_start_and_end(self):
        assert parse_range("bytes=0-499", 1000) == (0, 499)

    def test_open_ended(self):
        assert parse_range("bytes=500-", 1000) == (500, 999)

    def test_end_is_clamped_to_file_size(self):
        assert parse_range("bytes=900-5000", 1000) == (900, 999)

    def test_suffix_range(self):
        assert parse_range("bytes=-100", 1000) == (900, 999)
        assert parse_range("bytes=-5000", 1000) == (0, 999)

    def test_start_past_end_is_unsatisfiable(self):
        with pytest.raises(RangeNotSatisfiable):
            parse_range("bytes=1000-", 1000)

    def test_zero_suffix_is_unsatisfiable(self):
        with pytest.raises(RangeNotSatisfiable):
            parse_range("bytes=-0", 1000)

    @pytest.mark.parametrize(
        "header", ["bytes=0-1,5-9", "items=0-5", "bytes=-", "bytes=abc-def", "bytes=9-3"]
    )
    def test_unusable_headers_are_ignored(self, header):
        assert parse_range(header, 1000) is None


DATA = bytes(range(256)) * 40  # 10240 bytes


class FakeAfc:
    def __init__(self, seekable=True):
        self.seekable = seekable
        self.pos = 0
        self.closed = False

    async def stat(self, _path):
        return {"st_size": len(DATA)}

    async def fopen(self, _path):
        return 7

    async def fread(self, _handle, n):
        chunk = DATA[self.pos : self.pos + n]
        self.pos += len(chunk)
        return chunk

    async def fclose(self, _handle):
        self.closed = True


def _stream(monkeypatch, afc, *args):
    @contextlib.asynccontextmanager
    async def fake_pool(_udid, _label=""):
        yield afc

    async def fake_seek(a, _handle, offset):
        if not a.seekable:
            return False
        a.pos = offset
        return True

    monkeypatch.setattr(afc_pool, "pooled_afc", fake_pool)
    monkeypatch.setattr(ios_device, "_afc_seek", fake_seek)
    monkeypatch.setattr(ios_device, "parse_afc_path", lambda _p: ("udid", "/DCIM/x.MOV"))

    async def run():
        return b"".join(
            [c async for c in ios_device.stream_ios_file("afc://x", *args, chunk_size=1000)]
        )

    return asyncio.run(run())


class TestStreamIosFile:
    def test_whole_file(self, monkeypatch):
        assert _stream(monkeypatch, FakeAfc()) == DATA

    def test_range_in_the_middle(self, monkeypatch):
        assert _stream(monkeypatch, FakeAfc(), 2500, 6499) == DATA[2500:6500]

    def test_range_at_the_end(self, monkeypatch):
        assert _stream(monkeypatch, FakeAfc(), 10000, 10239) == DATA[10000:]

    def test_end_past_file_size_is_clamped(self, monkeypatch):
        assert _stream(monkeypatch, FakeAfc(), 10000, 99999) == DATA[10000:]

    def test_falls_back_to_read_and_discard_without_seek(self, monkeypatch):
        assert _stream(monkeypatch, FakeAfc(seekable=False), 2500, 6499) == DATA[2500:6500]

    def test_handle_is_closed(self, monkeypatch):
        afc = FakeAfc()
        _stream(monkeypatch, afc, 0, 99)
        assert afc.closed
