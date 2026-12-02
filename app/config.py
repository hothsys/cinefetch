"""Application identity, loaded from `app.conf`.

`app.conf` is a flat `KEY="value"` file so the install scripts can `source` it
directly while Python parses it here. Every name-derived string in the backend
comes from this module: change `app.conf`, and the log file, cache directory,
logger namespace, environment overrides, bundle id, and launchd label all
follow.
"""

import os
import shlex

CONF_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.conf")


def _load(path: str) -> dict[str, str]:
    """Parse a shell-style `KEY="value"` file. Comments and blanks are skipped.

    Values go through `shlex` with POSIX rules so this reader agrees with the
    `source app.conf` the install scripts do. That matters for trailing
    comments (`APP_PORT="8080"  # moved`), which shell strips: parsing them
    naively here would leave the two readers silently disagreeing about the
    app's name. A `#` inside quotes stays part of the value, as in shell.
    """
    values: dict[str, str] = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                parts = shlex.split(value, comments=True)
                values[key.strip()] = parts[0] if parts else ""
    except FileNotFoundError:
        raise RuntimeError(
            f"Missing configuration file: {path}\n"
            "It defines the application name and must sit next to the app/ package."
        ) from None
    return values


_conf = _load(CONF_PATH)


def _required(key: str) -> str:
    value = _conf.get(key, "").strip()
    if not value:
        raise RuntimeError(f"{key} is missing or empty in {CONF_PATH}")
    return value


#: Display name, e.g. "CineFetch".
NAME = _required("APP_NAME")

#: Lowercase identifier, e.g. "cinefetch".
SLUG = _required("APP_SLUG")


def _port() -> int:
    raw = _required("APP_PORT")
    try:
        value = int(raw)
    except ValueError:
        raise RuntimeError(f"APP_PORT must be a number, got {raw!r} in {CONF_PATH}") from None
    if not 1 <= value <= 65535:
        raise RuntimeError(f"APP_PORT must be between 1 and 65535, got {value} in {CONF_PATH}")
    return value


HOST = "127.0.0.1"

#: Port the local server binds on.
PORT = _port()

URL = f"http://localhost:{PORT}"

LOG_FILENAME = f"{SLUG}.log"
CACHE_DIRNAME = f".{SLUG}_cache"

#: Environment variables that override the log, cache and volumes locations.
LOG_DIR_ENV = f"{SLUG.upper()}_LOG_DIR"
CACHE_DIR_ENV = f"{SLUG.upper()}_CACHE_DIR"
#: Test harnesses point this at a fixture folder instead of /Volumes.
VOLUMES_DIR_ENV = f"{SLUG.upper()}_VOLUMES_DIR"

#: macOS identifiers. Mirrored by scripts/_config.sh for the installer.
BUNDLE_ID = f"com.{SLUG}.app"
AGENT_LABEL = f"com.{SLUG}.server"
