#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
mkdir -p backups
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
target="backups/meal-$stamp"
mkdir -p "$target"
python3 - "$target" <<'PY'
import sqlite3,sys,pathlib,shutil
target=pathlib.Path(sys.argv[1])
with sqlite3.connect("file:data/meal.db?mode=ro",uri=True) as src, sqlite3.connect(target/"meal.db") as dst:
    src.backup(dst)
    assert dst.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
shutil.copytree("data/uploads",target/"uploads",dirs_exist_ok=True)
PY
tar -czf "$target.tar.gz" -C "$target" .
rm -rf "$target"
echo "Backup: $target.tar.gz"
