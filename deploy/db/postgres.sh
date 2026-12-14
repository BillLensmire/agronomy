# PostgreSQL backend for the deploy kit. Sourced by deploy.conf when DB_ENGINE=postgres; not run directly.
# Implements the database interface (see deploy/db/sqlite.sh for the other engine):
#   DB_SERVICE_AFTER  systemd unit the app waits for
#   DB_RUN_AS         command prefix for manage.py migrate (empty = run as root)
#   DB_BACKUP_EXT     file extension of a backup made by db_backup
#   DB_ENV_READY      set by db_setup to 1 when db_url can be written into a new .env
#   db_packages / db_setup / db_check_exposure / db_url / db_backup OUT / db_restore FILE
# STANDARD.md E.10a, F.4.

DB_SERVICE_AFTER="postgresql.service"
DB_RUN_AS=""
DB_BACKUP_EXT=".sql.gz"
DB_ENV_READY=""
DB_PASSWORD=""

# Major version of the `postgresql` metapackage on this distro (Debian 13 = 17, Ubuntu 24.04 = 16).
pg_major() { apt-cache depends postgresql 2>/dev/null | sed -n 's/^ *Depends: postgresql-\([0-9][0-9]*\)$/\1/p' | head -1; }

# DB_EXTENSIONS (deploy.conf) maps to OS packages; "vector" = pgvector (postgresql-NN-pgvector on Debian 13
# and Ubuntu 24.04; Ubuntu 22.04 has no such package and needs the PGDG repository first).
db_packages() {
    local pkgs="postgresql libpq-dev" ver ext
    ver="$(pg_major)"
    for ext in ${DB_EXTENSIONS:-}; do
        case "$ext" in
            vector) [ -n "$ver" ] || { echo "db/postgres.sh: cannot work out the PostgreSQL version for pgvector." >&2; exit 1; }
                    pkgs="$pkgs postgresql-$ver-pgvector" ;;
            *) echo "db/postgres.sh: no package mapping for extension '$ext'." >&2; exit 1 ;;
        esac
    done
    echo "$pkgs"
}

# Creates the role and database the first time. The password is only known on that first run,
# so DB_ENV_READY stays empty on a re-run (install.sh then needs an existing .env).
db_setup() {
    if ! sudo -u postgres psql -tAc "SELECT 1 FROM pg_roles WHERE rolname='$DB_USER'" | grep -q 1; then
        DB_PASSWORD="$(openssl rand -hex 16)"
        # Password goes in on stdin so it never shows in the process list (E.10a).
        echo "CREATE ROLE $DB_USER LOGIN PASSWORD '$DB_PASSWORD'" | sudo -u postgres psql
        sudo -u postgres psql -c "CREATE DATABASE $DB_NAME OWNER $DB_USER"
        DB_ENV_READY=1
    else
        echo "Database role $DB_USER already exists; leaving it alone."
    fi
    # Extensions are created here, as the postgres superuser, because the app's own role must not be one
    # and migrations run (build.sh) before any app-specific step. Safe to repeat.
    local ext
    for ext in ${DB_EXTENSIONS:-}; do
        sudo -u postgres psql -v ON_ERROR_STOP=1 -d "$DB_NAME" -c "CREATE EXTENSION IF NOT EXISTS \"$ext\""
    done
}

# Postgres must only listen on this machine (the Debian default).
db_check_exposure() {
    if ss -ltn | awk '{print $4}' | grep -E ':5432$' | grep -vE '^(127\.0\.0\.1|\[::1\]|::1):5432$'; then
        echo "WARNING: PostgreSQL listens on a public address. Set listen_addresses = 'localhost' in postgresql.conf."
    fi
}

# Value for DATABASE_URL in .env. Random hex needs no percent-encoding.
db_url() { echo "postgres://$DB_USER:$DB_PASSWORD@localhost:5432/$DB_NAME"; }

db_backup() {
    sudo -u postgres pg_dump "$DB_NAME" | gzip > "$1"
}

# Replaces the database with the contents of a backup made by db_backup. The caller stops the app first.
db_restore() {
    sudo -u postgres dropdb --if-exists "$DB_NAME"
    sudo -u postgres createdb -O "$DB_USER" "$DB_NAME"
    gunzip -c "$1" | sudo -u postgres psql -q -v ON_ERROR_STOP=1 "$DB_NAME"
}
