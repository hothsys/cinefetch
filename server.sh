#!/usr/bin/env bash
# Start, stop, and check on the CineFetch server. Part of the org-wide ./server.sh
# launch convention (hothsys/.github#57).
#
#   ./server.sh start  set up .venv and install dependencies, then run in the background and open the browser
#   ./server.sh stop           shut it down
#   ./server.sh restart
#   ./server.sh status
#   ./server.sh logs           follow this run's log

set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PID_FILE="$APP_DIR/.server.pid"
PORT_FILE="$APP_DIR/.server.port"
LOG_FILE="$APP_DIR/.server.log"
DEFAULT_PORT=8080
APP_TITLE="CineFetch"

# app.conf is the single source of truth for the port the server binds:
# run.py takes no port argument, app/config.py reads APP_PORT from this file.
# Source it the same way the install scripts do (scripts/_config.sh).
# shellcheck source=app.conf disable=SC1091
source "$APP_DIR/app.conf"

running_pid() {
  [[ -f "$PID_FILE" ]] || return 1
  local pid
  pid="$(cat "$PID_FILE")"
  if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
    echo "$pid"
    return 0
  fi
  # Stale PID file from a crash or reboot
  rm -f "$PID_FILE" "$PORT_FILE"
  return 1
}

port_in_use() {
  # Python is already a requirement, so use it instead of lsof (not always installed on Linux)
  python3 -c 'import socket, sys; sys.exit(socket.socket().connect_ex(("127.0.0.1", int(sys.argv[1]))) != 0)' "$1"
}

open_browser() {
  if command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$1" >/dev/null 2>&1 || true
  else
    open "$1" 2>/dev/null || true
  fi
}

ensure_venv() {
  # Create .venv and install requirements.txt on first run and whenever
  # requirements.txt changes. Apps with no real dependencies skip this.
  local venv="$APP_DIR/.venv" req="$APP_DIR/requirements.txt"
  [[ -f "$req" ]] || return 0
  grep -q -v -E '^\s*(#|$)' "$req" || return 0
  if [[ ! -x "$venv/bin/python" || "$req" -nt "$venv/.installed" ]]; then
    echo "Setting up .venv and installing dependencies (first run can take a minute)..."
    python3 -m venv "$venv"
    "$venv/bin/pip" install -r "$req"
    touch "$venv/.installed"
  fi
}


start() {
  # The port comes from app.conf (APP_PORT). There is no CLI port argument:
  # run.py has no way to receive one, so a passed-in port could only be
  # polled and displayed while the server bound a different port.
  local port="${APP_PORT:-$DEFAULT_PORT}"
  local pid
  if pid="$(running_pid)"; then
    echo "$APP_TITLE is already running (PID $pid) at http://localhost:$(cat "$PORT_FILE")"
    open_browser "http://localhost:$(cat "$PORT_FILE")"
    return 0
  fi
  if port_in_use "$port"; then
    echo "Port $port is already in use by another program. Change APP_PORT in app.conf." >&2
    return 1
  fi
  ensure_venv


  echo "Starting $APP_TITLE on port $port (log: ${LOG_FILE#"$APP_DIR"/})..."
  nohup "$APP_DIR/.venv/bin/python" -u "$APP_DIR/run.py" --server >"$LOG_FILE" 2>&1 &
  echo $! >"$PID_FILE"
  echo "$port" >"$PORT_FILE"

  # Wait for the server to start listening (up to 10 minutes; the first run
  # may install dependencies first)
  local started=$SECONDS
  for _ in $(seq 1 2400); do
    if port_in_use "$port"; then
      echo "$APP_TITLE started in $((SECONDS - started)) s (PID $(cat "$PID_FILE")) at http://localhost:$port"
      open_browser "http://localhost:$port"
      return 0
    fi
    if ! running_pid >/dev/null; then
      tail -n 30 "$LOG_FILE" | sed 's/^/  /' >&2
      echo "$APP_TITLE failed to start; the log lines above say why (full log: $0 logs)." >&2
      return 1
    fi
    sleep 0.25
  done
  echo "$APP_TITLE is running but not yet listening on port $port; check: $0 logs" >&2
  return 1
}

stop() {
  local pid
  if ! pid="$(running_pid)"; then
    echo "$APP_TITLE is not running."
    return 0
  fi
  echo "Stopping $APP_TITLE (PID $pid)..."
  kill "$pid"
  for _ in $(seq 1 20); do
    kill -0 "$pid" 2>/dev/null || break
    sleep 0.25
  done
  if kill -0 "$pid" 2>/dev/null; then
    echo "Server did not exit cleanly; forcing it."
    kill -9 "$pid"
  fi
  rm -f "$PID_FILE" "$PORT_FILE"
  echo "$APP_TITLE stopped."
}

status() {
  local pid
  if pid="$(running_pid)"; then
    echo "$APP_TITLE is running (PID $pid) at http://localhost:$(cat "$PORT_FILE")"
  else
    echo "$APP_TITLE is not running."
    return 1
  fi
}

case "${1:-}" in
  start)   start ;;
  stop)    stop ;;
  restart) stop; start ;;
  status)  status ;;
  logs)    touch "$LOG_FILE"; tail -n 50 -f "$LOG_FILE" ;;
  *)
    echo "Usage: $0 {start|stop|restart|status|logs}" >&2
    exit 1
    ;;
esac
