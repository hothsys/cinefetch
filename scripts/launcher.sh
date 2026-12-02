#!/bin/bash
# The app bundle's executable (Contents/MacOS/<AppName>).
#
# The launchd agent normally keeps the server running, so this usually just
# opens the browser. If the agent isn't loaded (or the server died), it starts
# the server first and waits for the port to come up.
#
# Name-agnostic: the identity comes from the app.conf copied into Resources/,
# the same file the Python backend reads.

set -u

RESOURCES="$(cd "$(dirname "$0")/../Resources" && pwd)"
PYTHON="$RESOURCES/venv/bin/python"

# shellcheck disable=SC1091
source "$RESOURCES/app.conf"
PORT="$APP_PORT"
URL="http://localhost:$PORT"
LOG="$HOME/Library/Logs/$APP_NAME/$APP_SLUG.log"

port_open() {
    /usr/bin/nc -z 127.0.0.1 "$PORT" >/dev/null 2>&1
}

if ! port_open; then
    cd "$RESOURCES" || exit 1
    "$PYTHON" "$RESOURCES/run.py" --server >/dev/null 2>&1 &
    for _ in $(seq 1 40); do
        port_open && break
        sleep 0.25
    done
fi

if ! port_open; then
    /usr/bin/osascript -e "display alert \"$APP_NAME could not start\" message \"The server did not come up on port $PORT. See $LOG.\""
    exit 1
fi

/usr/bin/open "$URL"
