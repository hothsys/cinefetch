"""Where the app keeps its cache and log files.

Run from a checkout, everything lives beside the code so it's easy to inspect
and delete. Installed under `/Applications`, the bundle is owned by root and is
not writable by the logged-in user, so we fall back to the standard per-user
locations under `~/Library/`. Both can be overridden with an environment
variable.

All the actual names come from `app/config.py`, which reads `app.conf`.
"""

import os
from pathlib import Path

from app import config

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _project_root_is_writable() -> bool:
    return os.access(_PROJECT_ROOT, os.W_OK)


def cache_dir() -> str:
    """Directory for thumbnails and the per-device deleted-photo lists."""
    override = os.environ.get(config.CACHE_DIR_ENV)
    if override:
        return os.path.expanduser(override)
    if _project_root_is_writable():
        return os.path.join(_PROJECT_ROOT, config.CACHE_DIRNAME)
    return str(Path.home() / "Library" / "Caches" / config.NAME)


def log_dir() -> str:
    """Directory for the log file and its rotated siblings."""
    override = os.environ.get(config.LOG_DIR_ENV)
    if override:
        return os.path.expanduser(override)
    if _project_root_is_writable():
        return _PROJECT_ROOT
    return str(Path.home() / "Library" / "Logs" / config.NAME)
