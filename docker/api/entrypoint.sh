#!/bin/sh
# Bring the database schema up to date, then start the API.
#
# Migrations run on every start. That is safe to repeat: when the database is already current,
# "upgrade head" does nothing. If a migration fails, the container stops here with the reason,
# instead of starting an API that talks to a half-built schema.
set -eu

echo "Applying database migrations..."
alembic upgrade head

echo "Starting the API on port 8000..."
exec uvicorn issue_solver.api.main:app --host 0.0.0.0 --port 8000
