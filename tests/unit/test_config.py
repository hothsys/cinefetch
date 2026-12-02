"""Unit tests for app.conf parsing in app.config."""

import pytest

from app import config


class TestLoad:
    def test_parses_quoted_value(self, tmp_path):
        conf = tmp_path / "app.conf"
        conf.write_text('APP_NAME="CineFetch"\n')
        assert config._load(str(conf)) == {"APP_NAME": "CineFetch"}

    def test_skips_comments_and_blanks(self, tmp_path):
        conf = tmp_path / "app.conf"
        conf.write_text('# a comment\n\n   \nAPP_SLUG="cinefetch"\n')
        assert config._load(str(conf)) == {"APP_SLUG": "cinefetch"}

    def test_skips_lines_without_equals(self, tmp_path):
        conf = tmp_path / "app.conf"
        conf.write_text('not a setting\nAPP_PORT="8080"\n')
        assert config._load(str(conf)) == {"APP_PORT": "8080"}

    def test_trailing_comment_stripped_like_shell(self, tmp_path):
        conf = tmp_path / "app.conf"
        conf.write_text('APP_PORT="8080"  # moved\n')
        assert config._load(str(conf))["APP_PORT"] == "8080"

    def test_hash_inside_quotes_preserved(self, tmp_path):
        conf = tmp_path / "app.conf"
        conf.write_text('APP_NAME="Cine # Fetch"\n')
        assert config._load(str(conf))["APP_NAME"] == "Cine # Fetch"

    def test_unquoted_value(self, tmp_path):
        conf = tmp_path / "app.conf"
        conf.write_text("APP_SLUG=cinefetch\n")
        assert config._load(str(conf))["APP_SLUG"] == "cinefetch"

    def test_empty_quoted_value(self, tmp_path):
        conf = tmp_path / "app.conf"
        conf.write_text('APP_NAME=""\n')
        assert config._load(str(conf))["APP_NAME"] == ""

    def test_missing_file_raises(self, tmp_path):
        with pytest.raises(RuntimeError, match="Missing configuration file"):
            config._load(str(tmp_path / "nope.conf"))


class TestRequired:
    def test_missing_key_raises(self, monkeypatch):
        monkeypatch.setattr(config, "_conf", {})
        with pytest.raises(RuntimeError, match="APP_NAME is missing or empty"):
            config._required("APP_NAME")

    def test_blank_value_raises(self, monkeypatch):
        monkeypatch.setattr(config, "_conf", {"APP_NAME": "   "})
        with pytest.raises(RuntimeError, match="APP_NAME is missing or empty"):
            config._required("APP_NAME")

    def test_value_returned_stripped(self, monkeypatch):
        monkeypatch.setattr(config, "_conf", {"APP_NAME": " CineFetch "})
        assert config._required("APP_NAME") == "CineFetch"


class TestPort:
    def test_valid_port(self, monkeypatch):
        monkeypatch.setattr(config, "_conf", {"APP_PORT": "8080"})
        assert config._port() == 8080

    def test_non_numeric_raises(self, monkeypatch):
        monkeypatch.setattr(config, "_conf", {"APP_PORT": "abc"})
        with pytest.raises(RuntimeError, match="APP_PORT must be a number"):
            config._port()

    def test_zero_raises(self, monkeypatch):
        monkeypatch.setattr(config, "_conf", {"APP_PORT": "0"})
        with pytest.raises(RuntimeError, match="between 1 and 65535"):
            config._port()

    def test_too_large_raises(self, monkeypatch):
        monkeypatch.setattr(config, "_conf", {"APP_PORT": "65536"})
        with pytest.raises(RuntimeError, match="between 1 and 65535"):
            config._port()

    def test_boundary_ports(self, monkeypatch):
        monkeypatch.setattr(config, "_conf", {"APP_PORT": "1"})
        assert config._port() == 1
        monkeypatch.setattr(config, "_conf", {"APP_PORT": "65535"})
        assert config._port() == 65535
