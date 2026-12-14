#!/usr/bin/env bash
# Usage: build.sh APP_DIR [PYTHON]. Installs requirements, migrates, collects static files,
# checks the deploy settings, and locks down file ownership. STANDARD.md F.1, F.3, F.7.
# STRICT_CHECK=1 (see deploy.conf) makes a failing `check --deploy` stop the build (G.5).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$HERE/deploy.conf"   # DB_RUN_AS
APP_DIR="$1"; PYTHON="${2:-python3}"
cd "$APP_DIR"
[ -d venv ] || "$PYTHON" -m venv venv
venv/bin/pip install --upgrade pip
# The lock file pins exact versions; fall back to requirements.txt if it is missing.
venv/bin/pip install -r "$( [ -f requirements.lock ] && echo requirements.lock || echo requirements.txt )"
# DB_RUN_AS is empty for Postgres; for SQLite it is www-data so the database files keep the right owner.
$DB_RUN_AS venv/bin/python manage.py migrate --noinput
venv/bin/python manage.py collectstatic --noinput
if [ "${STRICT_CHECK:-0}" = 1 ]; then
    venv/bin/python manage.py check --deploy --fail-level WARNING
else
    venv/bin/python manage.py check --deploy || echo "WARNING: check --deploy reported problems; read the output above."
fi
chown -R root:www-data "$APP_DIR"
chmod -R g+rX,o-rwx "$APP_DIR"
