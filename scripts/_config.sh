# Shared by install.sh and uninstall.sh. Sourced, not executed.
#
# Loads the app identity from app.conf (the same file app/config.py reads) and
# derives every path and identifier the installer needs, so the scripts contain
# no hardcoded application name.

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [[ ! -f "$SRC/app.conf" ]]; then
    printf '\033[31merror:\033[0m %s not found. It defines the application name.\n' "$SRC/app.conf" >&2
    exit 1
fi

# shellcheck source=../app.conf disable=SC1091
source "$SRC/app.conf"

: "${APP_NAME:?APP_NAME is missing or empty in app.conf}"
: "${APP_SLUG:?APP_SLUG is missing or empty in app.conf}"
: "${APP_PORT:?APP_PORT is missing or empty in app.conf}"

[[ "$APP_PORT" =~ ^[0-9]+$ ]] && (( APP_PORT >= 1 && APP_PORT <= 65535 )) || {
    printf '\033[31merror:\033[0m APP_PORT must be a number between 1 and 65535, got "%s".\n' "$APP_PORT" >&2
    exit 1
}

APP_URL="http://localhost:$APP_PORT"

# Must match the derivations in app/config.py.
BUNDLE_ID="com.$APP_SLUG.app"
AGENT_LABEL="com.$APP_SLUG.server"

APP="/Applications/$APP_NAME.app"
CONTENTS="$APP/Contents"
MACOS="$CONTENTS/MacOS"
RESOURCES="$CONTENTS/Resources"
PLIST_DEST="/Library/LaunchAgents/$AGENT_LABEL.plist"

step() { printf '\n\033[1m==> %s\033[0m\n' "$1"; }
warn() { printf '\033[33mwarning:\033[0m %s\n' "$1"; }
fail() { printf '\033[31merror:\033[0m %s\n' "$1" >&2; exit 1; }
