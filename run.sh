#!/bin/bash

set -e
cd "$(dirname "$0")"

WAHA_NAME="${WAHA_NAME:-waha}"
WAHA_IMAGE="${WAHA_IMAGE:-devlikeapro/waha}"



WAHA_API_KEY="${WAHA_API_KEY:-leadcrm-local-key}"
APP_PID_FILE="app.pid"
APP_URL="http://127.0.0.1:8090"


if docker ps --format '{{.Names}}' | grep -qx "$WAHA_NAME"; then
  echo "WAHA: already running"
elif docker ps -a --format '{{.Names}}' | grep -qx "$WAHA_NAME"; then
  echo "WAHA: starting existing container..."
  docker start "$WAHA_NAME"
else
  echo "WAHA: creating container (first run)..."
  docker run -d --name "$WAHA_NAME" -p 3000:3000 \
    -e "WAHA_API_KEY=$WAHA_API_KEY" \
    -v waha_sessions:/app/.sessions "$WAHA_IMAGE"
fi




WAHA_UP=""
for _ in $(seq 1 30); do
  if curl -fs -o /dev/null --max-time 3 \
      -H "X-Api-Key: $WAHA_API_KEY" \
      "http://127.0.0.1:3000/api/sessions" 2>/dev/null; then
    WAHA_UP=1
    break
  fi
  sleep 2
done
if [ -n "$WAHA_UP" ]; then
  echo "WAHA: up on http://127.0.0.1:3000"
else
  echo "WAHA: still not answering after ~60s — check 'docker logs waha'"
  echo "      (a wrong WAHA_API_KEY also looks like this)"
fi




if pg_isready -h 127.0.0.1 -p 5432 >/dev/null 2>&1; then
  echo "Postgres: up on 127.0.0.1:5432"
else
  echo "Postgres: NOT reachable on 127.0.0.1:5432 — start the system"
  echo "          service first, then re-run this script."
fi




python3 -m venv .venv 2>/dev/null || true
.venv/bin/pip install -q -r requirements.txt
.venv/bin/playwright install chromium 2>/dev/null || true



if [ ! -d wa-gateway/node_modules/@whiskeysockets/baileys ] && command -v node >/dev/null 2>&1; then
  (cd wa-gateway && npm install --no-audit --no-fund) || true
fi




if curl -fs -o /dev/null --max-time 3 "$APP_URL/" 2>/dev/null; then
  echo "App: already answering on :8090"
  pgrep -f '[p]ython app.py' | head -1 > "$APP_PID_FILE" || true
else
  echo "App: starting..."
  LEADCRM_HOST="${LEADCRM_HOST:-0.0.0.0}" LEADCRM_PORT="${LEADCRM_PORT:-8090}" \
    setsid nohup .venv/bin/python app.py > app.log 2>&1 < /dev/null &
  sleep 3
  pgrep -f '[p]ython app.py' | head -1 > "$APP_PID_FILE" || true
  echo "App: started (PID $(cat "$APP_PID_FILE" 2>/dev/null || echo '?')), log: app.log"
fi

echo "Open: $APP_URL  (WhatsApp QR: $APP_URL/whatsapp)"
