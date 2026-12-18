#!/bin/sh
# Container entrypoint: optionally migrate, then serve.
set -e

if [ "${RUN_MIGRATIONS:-0}" = "1" ]; then
    # Uses MIGRATION_DATABASE_URL (direct connection), falling back to DATABASE_URL.
    python -m app.migrate
fi

exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --no-access-log
