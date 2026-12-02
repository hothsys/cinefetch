#!/bin/bash
#
# Remove the app: stops and deletes the login agent, then deletes the app
# bundle. Per-user caches and logs are left alone unless --purge is passed.
#
# Usage:  sudo ./scripts/uninstall.sh [--purge]
#
# Reads the application name from app.conf, so it always targets whatever
# install.sh installed.

set -euo pipefail

# shellcheck source=_config.sh
source "$(dirname "${BASH_SOURCE[0]}")/_config.sh"

PURGE="${1:-}"

[[ "$(id -u)" -eq 0 ]] || fail "Run with sudo: sudo $0"
TARGET_UID="${SUDO_UID:-}"

step "Stopping the login agent"
if [[ -n "$TARGET_UID" ]]; then
    launchctl bootout "gui/$TARGET_UID/$AGENT_LABEL" 2>/dev/null || true
fi

step "Removing $PLIST_DEST"
rm -f "$PLIST_DEST"

step "Removing $APP"
rm -rf "$APP"

if [[ "$PURGE" == "--purge" && -n "$TARGET_UID" ]]; then
    TARGET_USER="$(id -un "$TARGET_UID")"
    HOME_DIR="$(dscl . -read "/Users/$TARGET_USER" NFSHomeDirectory | awk '{print $2}')"
    step "Purging caches and logs for $TARGET_USER"
    rm -rf "$HOME_DIR/Library/Caches/$APP_NAME" "$HOME_DIR/Library/Logs/$APP_NAME"
fi

printf '\n\033[32m%s removed.\033[0m\n' "$APP_NAME"
if [[ "$PURGE" != "--purge" ]]; then
    printf 'Caches and logs kept at ~/Library/Caches/%s and ~/Library/Logs/%s.\n' "$APP_NAME" "$APP_NAME"
    printf 'Re-run with --purge to delete them. Other users on this Mac keep their own copies.\n'
fi
printf 'Imported photos are never touched.\n\n'
