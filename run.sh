#!/usr/bin/env bash
# Local development: database in Docker, Django + worker from the venv.  ./run.sh  → http://localhost:8000
set -euo pipefail
cd "$(dirname "$0")"
if docker container inspect regenagro-db >/dev/null 2>&1; then
  docker start regenagro-db >/dev/null
else
  docker volume inspect regenagro-pgdata >/dev/null 2>&1 || docker volume create regenagro-pgdata >/dev/null
  docker compose up -d db
fi
until docker exec regenagro-db pg_isready -U regenagro -q; do sleep 1; done
venv/bin/python manage.py migrate --noinput
venv/bin/python manage.py worker &
WORKER=$!
trap 'kill $WORKER 2>/dev/null' EXIT
venv/bin/python manage.py runserver "${1:-127.0.0.1:8000}"
