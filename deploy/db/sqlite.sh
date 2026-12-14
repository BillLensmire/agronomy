# SQLite backend for the deploy kit. Sourced by deploy.conf when DB_ENGINE=sqlite; not run directly.
# Same interface as deploy/db/postgres.sh. STANDARD.md E.10b, F.4.
#
# Why the file lives under /var/lib/<app> and not in the code folder:
#   - sync-code.sh runs `rsync --delete` on the code folder, which would wipe the database.
#   - the systemd sandbox (ProtectSystem=strict) lets the app write only under StateDirectory.
#   - SQLite also writes -wal/-shm/journal files next to the database, so the folder must be writable.
# Every process that opens the database must run as www-data. If root opens it first, it can leave
# root-owned -wal/-shm files that lock the app out. That is why migrate and backups run as www-data.

DB_PATH="${DB_PATH:-/var/lib/$APP_NAME/db.sqlite3}"
DB_SERVICE_AFTER=""
DB_RUN_AS="sudo -u www-data"
DB_BACKUP_EXT=".sqlite3.gz"
DB_ENV_READY=""

db_packages() { echo "sqlite3"; }

# Creates the folder (mode 700) and an empty database file (mode 600), both owned by www-data.
# Nothing to lose on a re-run: there is no password, so a missing .env can always be rebuilt.
db_setup() {
    install -d -m 700 -o www-data -g www-data "$(dirname "$DB_PATH")"
    if [ ! -e "$DB_PATH" ]; then
        install -m 600 -o www-data -g www-data /dev/null "$DB_PATH"
    else
        echo "Database file $DB_PATH already exists; leaving it alone."
    fi
    DB_ENV_READY=1
}

# No network listener to check; instead refuse a database inside the code folder (it would be wiped
# by sync-code.sh) and warn about loose permissions (STANDARD E.10b).
db_check_exposure() {
    case "$DB_PATH" in
        "$APP_DIR"/*) echo "ERROR: DB_PATH ($DB_PATH) is inside $APP_DIR; update.sh would delete it."; exit 1 ;;
    esac
    local mode
    mode="$(stat -c %a "$DB_PATH")"
    [ "$mode" = 600 ] || echo "WARNING: $DB_PATH has mode $mode; expected 600."
}

# Four slashes after the scheme = absolute path (django-environ).
db_url() { echo "sqlite:///$DB_PATH"; }

# Online-safe backup with SQLite's own .backup (a plain cp of a live database can be corrupt).
# Runs as www-data into the app's own folder, then root checks, compresses and removes the copy.
db_backup() {
    local tmp
    tmp="$(dirname "$DB_PATH")/.backup-$$.sqlite3"
    sudo -u www-data sh -c 'umask 077; sqlite3 "$1" ".backup \"$2\""' _ "$DB_PATH" "$tmp"
    if [ "$(sudo -u www-data sqlite3 "$tmp" 'PRAGMA integrity_check')" != ok ]; then
        rm -f "$tmp"
        echo "Backup failed the SQLite integrity check; nothing was written." >&2
        return 1
    fi
    gzip -c "$tmp" > "$1"
    rm -f "$tmp"
}

# Replaces the database with a backup made by db_backup. The caller stops the app first.
db_restore() {
    local tmp
    tmp="$(dirname "$DB_PATH")/.restore-$$.sqlite3"
    gunzip -c "$1" > "$tmp"
    if [ "$(sqlite3 "$tmp" 'PRAGMA integrity_check')" != ok ]; then
        rm -f "$tmp"
        echo "The backup failed the SQLite integrity check; the live database was not touched." >&2
        return 1
    fi
    rm -f "$DB_PATH" "$DB_PATH-wal" "$DB_PATH-shm"
    chown www-data:www-data "$tmp"
    chmod 600 "$tmp"
    mv "$tmp" "$DB_PATH"
}
