#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
if [ "$(id -u)" -ne 0 ]; then echo "Please run as root: sudo bash deploy.sh" >&2; exit 2; fi
if [ ! -f .env ]; then
  cp .env.example .env
  python3 - <<'PY'
from pathlib import Path
import secrets
p=Path(".env")
s=p.read_text().replace("MEAL_SECRET_KEY=\n","MEAL_SECRET_KEY="+secrets.token_hex(32)+"\n").replace("MEAL_GATEWAY_KEY=\n","MEAL_GATEWAY_KEY="+secrets.token_hex(32)+"\n")
p.write_text(s)
PY
  chmod 600 .env
  echo "Created .env. Configure company identity gateway, go-live date and internal port, then rerun."
  exit 2
fi
chmod 600 .env
if ! grep -Eq '^MEAL_GO_LIVE=[0-9]{4}-[0-9]{2}-[0-9]{2}$' .env; then
  echo "Set MEAL_GO_LIVE first." >&2; exit 2
fi
mkdir -p data/uploads backups
chown -R 10001:10001 data
if [ -f data/meal.db ]; then bash backup.sh; fi
docker compose config --quiet
docker compose build
docker compose up -d --wait
docker compose ps
