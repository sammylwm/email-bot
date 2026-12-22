#!/usr/bin/env bash

set -e

echo "Apply alembic migrations"
alembic -c /app/apps/backend/alembic.ini upgrade head
echo "Successfully applied migrations."

exec "$@"
