#!/usr/bin/env bash
# Nightly DB (+ media) backup. Run as root from cron, e.g. `0 2 * * * /path/backup-db.sh`.
# Settings come from deploy.conf next to this script. install.sh sets up the cron entry.
# STANDARD.md F.4.
set -euo pipefail
umask 077
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$HERE/deploy.conf"   # APP_NAME, DB_ENGINE, DB_NAME, BACKUP_DIR, MEDIA, OFFSITE_REMOTE

mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"
OUT="$BACKUP_DIR/$DB_NAME-$(date +%Y%m%d-%H%M%S)$DB_BACKUP_EXT"
db_backup "$OUT"   # pg_dump or sqlite3 .backup, depending on DB_ENGINE (deploy/db/)
echo "Backup: $OUT"
ls -1t "$BACKUP_DIR"/*"$DB_BACKUP_EXT" | tail -n +31 | xargs -r rm --   # keep the newest 30

# Uploads live outside the database; keep a copy alongside it.
if [ -d "$MEDIA" ]; then
    tar -czf "$BACKUP_DIR/$DB_NAME-media-$(date +%Y%m%d-%H%M%S).tar.gz" -C "$MEDIA" .
    ls -1t "$BACKUP_DIR"/*-media-*.tar.gz | tail -n +31 | xargs -r rm --
fi

if [ -n "$OFFSITE_REMOTE" ]; then
    command -v rclone >/dev/null || { echo "OFFSITE_REMOTE is set but rclone is not installed."; exit 1; }
    # copy, never sync: a compromised server must not be able to erase the remote history.
    # Configure the remote with write-only (no delete) credentials.
    rclone copy "$OUT" "$OFFSITE_REMOTE" && echo "Off-site copy: $OFFSITE_REMOTE"
fi
