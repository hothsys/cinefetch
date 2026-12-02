import argparse
import os
import socket
import sys
import threading
import webbrowser

import uvicorn

# Importable as `app.main:app` no matter what the working directory is, so the
# installed bundle and the launchd agent can run this file by absolute path.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app import config


def port_in_use() -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((config.HOST, config.PORT)) == 0


def open_browser():
    webbrowser.open(config.URL)


if __name__ == "__main__":
    if sys.version_info < (3, 10):  # noqa: UP036 - friendly error, not dead code
        print("Python 3.10+ is required")
        sys.exit(1)

    parser = argparse.ArgumentParser(description=config.NAME)
    parser.add_argument(
        "--server",
        action="store_true",
        help="Serve headless: no browser, no auto-reload. Used by the launchd agent.",
    )
    args = parser.parse_args()

    if args.server:
        # Another login session on this Mac already owns the port. Exit 0 so
        # launchd treats this as a clean stop and doesn't respawn us in a loop.
        if port_in_use():
            print(f"{config.NAME} is already serving {config.URL}")
            sys.exit(0)
    else:
        threading.Timer(1.5, open_browser).start()

    uvicorn.run(
        "app.main:app",
        host=config.HOST,
        port=config.PORT,
        reload=not args.server,
        timeout_graceful_shutdown=1,
        log_level="error",
    )
