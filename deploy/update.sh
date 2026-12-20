#!/usr/bin/env bash
# Update RP Lab on the VPS: back up the DB, pull main, rebuild the web app, restart, health-check.
# Run as root: bash /opt/rplab/deploy/update.sh
set -euo pipefail
APP_DIR=${APP_DIR:-/opt/rplab}
VENV=${VENV:-$APP_DIR/.venv-v4}
PORT=${PORT:-7861}
BACKUP_DIR=${BACKUP_DIR:-/root/backups}

cd "$APP_DIR"
mkdir -p "$BACKUP_DIR"
cp data/rplab.db "$BACKUP_DIR/rplab-$(git rev-parse --short HEAD)-$(date +%Y%m%d-%H%M).db"
git pull --ff-only
"$VENV/bin/pip" install -q -r requirements.txt
(cd webapp && npm ci --no-audit --no-fund && npm run build)
# A restart kills running turns. Wait up to 3 minutes for them to be saved (0 when the server is down).
for _ in $(seq 60); do
  running=$(curl -fsS --max-time 5 "http://127.0.0.1:$PORT/v4/turns/running" 2>/dev/null | tr -dc 0-9 || true)
  [ "${running:-0}" = 0 ] && break
  echo "waiting for $running running turn(s)"
  sleep 3
done
systemctl restart rplab
sleep 3
systemctl is-active rplab
curl -fsS -o /dev/null -w "vault/status http %{http_code}\n" "http://127.0.0.1:$PORT/v4/vault/status"
curl -fsS -o /dev/null -w "app/ http %{http_code}\n" "http://127.0.0.1:$PORT/app/"
