#!/usr/bin/env bash
# Usage: sync-code.sh SOURCE_DIR APP_DIR. Copies the project, keeping server-only files.
# Code ends up root-owned and read-only to the app (STANDARD.md F.1). EXTRA_EXCLUDES (deploy.conf)
# adds app-specific excludes; never exclude .env, which holds the server's secrets.
# Local SQLite files are excluded so a dev database never reaches (or is deleted on) the server.
set -euo pipefail
EXCLUDES=(--exclude '.git/' --exclude 'venv/' --exclude '.venv/' --exclude '.env' \
          --exclude 'staticfiles/' --exclude '__pycache__/' --exclude '.vscode/' --exclude 'media/' \
          --exclude '*.sqlite3' --exclude '*.sqlite3-wal' --exclude '*.sqlite3-shm')
for e in ${EXTRA_EXCLUDES:-}; do EXCLUDES+=(--exclude "$e"); done
rsync -a --delete "${EXCLUDES[@]}" "$1"/ "$2"/
chown -R root:www-data "$2"
chmod -R g+rX,o-rwx "$2"
