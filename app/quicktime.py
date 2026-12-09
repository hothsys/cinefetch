"""Hand a video to QuickTime Player as a stream from this server."""

import subprocess
from urllib.parse import quote

from app import config

# QuickTime Player's "Open Location": the URL arrives as the first script argument,
# so it is never part of the AppleScript source.
_SCRIPT = (
    "on run argv",
    'tell application "QuickTime Player"',
    "activate",
    "open location (item 1 of argv)",
    "end tell",
    "end run",
)


def stream_url(path: str) -> str:
    """The URL of the ranged /api/file stream for `path`, as QuickTime can open it."""
    return f"http://{config.HOST}:{config.PORT}/api/file?path={quote(path, safe='')}"


def open_stream(path: str) -> None:
    """Open the stream for `path` in QuickTime Player. Raises RuntimeError if it can't."""
    cmd = ["osascript"]
    for line in _SCRIPT:
        cmd += ["-e", line]
    cmd.append(stream_url(path))
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise RuntimeError(f"Could not run QuickTime Player: {e}") from e
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "QuickTime Player did not open the stream")
