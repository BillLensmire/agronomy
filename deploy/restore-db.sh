#!/usr/bin/env bash
# Restore the database from a backup made by backup-db.sh. Run as root:
#   sudo ./deploy/restore-db.sh /var/backups/myapp/myapp-20260101-020000.sql.gz
# Stops the app, replaces the database, starts the app. DESTRUCTIVE: the live database is replaced.
# Use it to test a restore (STANDARD.md F.5), ideally on a spare copy of the server first.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$HERE/deploy.conf"

[ "$(id -u)" -eq 0 ] || { echo "Run as root (sudo)."; exit 1; }
FILE="${1:-}"
[ -f "$FILE" ] || { echo "Usage: restore-db.sh BACKUP_FILE (a *$DB_BACKUP_EXT file from $BACKUP_DIR)"; exit 1; }
case "$FILE" in *"$DB_BACKUP_EXT") ;; *) echo "Expected a *$DB_BACKUP_EXT file for DB_ENGINE=$DB_ENGINE."; exit 1 ;; esac

if [ "${YES:-}" != 1 ]; then
    read -r -p "Replace the live $DB_ENGINE database of $APP_NAME with $FILE? [y/N] " answer
    [ "$answer" = y ] || { echo "Cancelled."; exit 1; }
fi

systemctl stop "$APP_NAME"
db_restore "$FILE"
systemctl start "$APP_NAME"
echo "Restored $FILE. Check: systemctl status $APP_NAME, then log in and look at recent data. Record the date (F.5)."
