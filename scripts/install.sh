#!/bin/bash
#
# Install the app for every user on this Mac:
#
#   1. Builds /Applications/<AppName>.app (a self-contained bundle with its own
#      Python virtualenv) so the app shows up in the Applications folder.
#   2. Installs a launchd agent in /Library/LaunchAgents so the server starts
#      automatically when any user logs in.
#
# Usage:  sudo ./scripts/install.sh
#
# The application name is not hardcoded here: it comes from app.conf, via
# scripts/_config.sh. See docs/installation.md for what each step does and how
# to do it by hand.

set -euo pipefail

# Defines APP_NAME, APP_SLUG, BUNDLE_ID, AGENT_LABEL, APP, CONTENTS, MACOS,
# RESOURCES, PLIST_DEST, SRC, and the step/warn/fail helpers.
# shellcheck source=_config.sh
source "$(dirname "${BASH_SOURCE[0]}")/_config.sh"

# --- Preflight ---------------------------------------------------------------

[[ "$(uname)" == "Darwin" ]] || fail "$APP_NAME is macOS-only."
[[ "$(id -u)" -eq 0 ]] || fail "Run with sudo: sudo $0"

# The user who invoked sudo: the LaunchAgent is loaded into *their* GUI session
# so the server starts now instead of only at their next login.
TARGET_UID="${SUDO_UID:-}"
[[ -n "$TARGET_UID" ]] || fail "Could not determine the invoking user. Run via sudo, not as root directly."

PYTHON="$(command -v python3 || true)"
[[ -n "$PYTHON" ]] || fail "python3 not found. Install it (e.g. 'brew install python@3.12') and retry."

"$PYTHON" - <<'PY' || fail "Python 3.10+ is required."
import sys
sys.exit(0 if sys.version_info >= (3, 10) else 1)
PY

command -v ffmpeg >/dev/null 2>&1 || \
    warn "ffmpeg not found; video thumbnails will show a placeholder. Install with: brew install ffmpeg"

# --- 1. Stop anything already running ----------------------------------------

step "Stopping any running $APP_NAME service"
launchctl bootout "gui/$TARGET_UID/$AGENT_LABEL" 2>/dev/null || true

# --- 2. Build the app bundle -------------------------------------------------

step "Building $APP"
rm -rf "$APP"
mkdir -p "$MACOS" "$RESOURCES"

# app.conf ships inside the bundle: the backend and the launcher both read it.
cp -R "$SRC/app" "$RESOURCES/app"
cp -R "$SRC/static" "$RESOURCES/static"
cp "$SRC/run.py" "$SRC/requirements.txt" "$SRC/app.conf" "$RESOURCES/"
find "$RESOURCES" -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true

# Fill the templates from app.conf. Placeholders: @APP_NAME@, @BUNDLE_ID@,
# @AGENT_LABEL@, @RESOURCES@, @APP_PORT@.
render() {
    sed -e "s|@APP_NAME@|$APP_NAME|g" \
        -e "s|@BUNDLE_ID@|$BUNDLE_ID|g" \
        -e "s|@AGENT_LABEL@|$AGENT_LABEL|g" \
        -e "s|@RESOURCES@|$RESOURCES|g" \
        -e "s|@APP_PORT@|$APP_PORT|g" \
        "$1" > "$2"
}

render "$SRC/scripts/Info.plist.in" "$CONTENTS/Info.plist"
plutil -lint "$CONTENTS/Info.plist" >/dev/null || fail "Generated Info.plist is malformed."

cp "$SRC/scripts/launcher.sh" "$MACOS/$APP_NAME"
chmod +x "$MACOS/$APP_NAME"

# --- 3. Create the bundled virtualenv ----------------------------------------

step "Creating the virtualenv and installing dependencies (this takes a minute)"
"$PYTHON" -m venv "$RESOURCES/venv"
"$RESOURCES/venv/bin/pip" install --quiet --upgrade pip
"$RESOURCES/venv/bin/pip" install --quiet -r "$RESOURCES/requirements.txt"

# --- 4. Icon -----------------------------------------------------------------

step "Generating the app icon"
"$RESOURCES/venv/bin/python" "$SRC/scripts/make_icon.py" "$RESOURCES/$APP_NAME.icns"

# --- 5. Permissions ----------------------------------------------------------

step "Setting ownership and clearing the quarantine flag"
chown -R root:wheel "$APP"
chmod -R go-w "$APP"
# Files copied out of a downloaded archive carry com.apple.quarantine, which
# makes Gatekeeper refuse to launch the bundle.
xattr -dr com.apple.quarantine "$APP" 2>/dev/null || true
# Nudge Finder + LaunchServices to pick up the new bundle and its icon.
touch "$APP"
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister \
    -f "$APP" >/dev/null 2>&1 || true

# --- 6. Install the login agent ----------------------------------------------

step "Installing the login agent at $PLIST_DEST"
render "$SRC/scripts/launchagent.plist.in" "/tmp/$AGENT_LABEL.plist"
plutil -lint "/tmp/$AGENT_LABEL.plist" >/dev/null || fail "Generated launch agent plist is malformed."
install -o root -g wheel -m 644 "/tmp/$AGENT_LABEL.plist" "$PLIST_DEST"
rm -f "/tmp/$AGENT_LABEL.plist"

step "Starting the service for the current user"
launchctl bootstrap "gui/$TARGET_UID" "$PLIST_DEST"
launchctl enable "gui/$TARGET_UID/$AGENT_LABEL"

# --- Done --------------------------------------------------------------------

printf '\n\033[32m%s installed.\033[0m\n\n' "$APP_NAME"
printf '  App:          %s\n' "$APP"
printf '  Login agent:  %s (all users)\n' "$PLIST_DEST"
printf '  Server:       %s\n' "$APP_URL"
printf '  Logs:         ~/Library/Logs/%s/%s.log\n\n' "$APP_NAME" "$APP_SLUG"
printf 'The server is running now and will start automatically at every login.\n'
printf 'Open %s from the Applications folder to bring up the UI.\n' "$APP_NAME"
printf 'To remove it: sudo ./scripts/uninstall.sh\n\n'
