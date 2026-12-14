#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
echo "Do not replace production data with an old database without an approved backup/restore plan."
echo "For source rollback, use a verified previous release commit in a separate checkout; reuse the current .env/data only when schema-compatible."
echo "A source rollback never deletes data automatically."
docker compose ps
