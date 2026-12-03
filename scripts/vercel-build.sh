#!/usr/bin/env bash
# Vercel build: compile the frontend, then apply database migrations once per build.
# The database URL comes from the Neon integration env vars; it is never printed.
set -euo pipefail

npm run build

URL="${DATABASE_URL_UNPOOLED:-${POSTGRES_URL_NON_POOLING:-${DATABASE_URL:-${POSTGRES_URL:-}}}}"
if [ -z "$URL" ]; then
  echo "ERROR: no Postgres URL (DATABASE_URL_UNPOOLED / POSTGRES_URL_NON_POOLING / DATABASE_URL / POSTGRES_URL) in the build environment; refusing to deploy without migrations." >&2
  exit 1
fi

python3 -m venv /tmp/abutron-migrate
/tmp/abutron-migrate/bin/pip install --quiet -r backend/requirements.txt
cd backend
DATABASE_URL="$URL" /tmp/abutron-migrate/bin/alembic upgrade head
echo "Database migrations applied (alembic upgrade head)."
