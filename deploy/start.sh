#!/usr/bin/env bash
# Run Postgres and the app together. If either one stops, stop the container so the
# platform replaces it, instead of serving a page without a database.
set -euo pipefail

postgres &
database=$!
until pg_isready --quiet --dbname=postgres; do
    kill -0 "$database" || exit 1
    sleep 0.1
done

export DATABASE_URL="postgresql:///postgres?host=/tmp"
uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8080}" &
web=$!

stop() {
    trap - TERM INT
    kill -TERM "$web" 2>/dev/null || true
    wait "$web" || true
    kill -INT "$database" 2>/dev/null || true
    wait "$database" || true
    exit 0
}
trap stop TERM INT

wait -n || true
echo "A process stopped; stopping the container." >&2
exit 1
