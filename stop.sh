#!/bin/bash
set -e
cd "$(dirname "$0")"




if [ -f app.pid ]; then
  PID="$(cat app.pid)"
  if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then
    kill "$PID" 2>/dev/null || true
    echo "App: stopped (PID $PID)"
  else
    echo "App: not running (stale pidfile)"
  fi
  rm -f app.pid
fi
if pgrep -f '[p]ython app.py' >/dev/null; then
  pkill -f '[p]ython app.py' || true
  echo "App: stopped any remaining app.py process"
fi




if docker ps --format '{{.Names}}' | grep -qx waha; then
  docker stop waha
  echo "WAHA: stopped"
else
  echo "WAHA: already stopped"
fi

echo "Done. (Postgres left running.)"
