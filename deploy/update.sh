#!/usr/bin/env bash
# Pull the latest main, rebuild the web app and restart the service. Run as root on the VPS.
set -euo pipefail
APP_DIR=${APP_DIR:-/opt/rplab}
cd "$APP_DIR"
sudo -u rplab git pull --ff-only
sudo -u rplab .venv/bin/pip install -q -r requirements.txt
cd webapp
sudo -u rplab npm ci --no-audit --no-fund
sudo -u rplab npm run build
systemctl restart rplab
sleep 2
systemctl --no-pager --lines=5 status rplab
curl -fsS -o /dev/null -w "http %{http_code}\n" http://127.0.0.1:8800/v4/vault/status
