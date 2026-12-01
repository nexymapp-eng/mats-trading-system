#!/bin/sh
# MATS core-v2 — apply every migration in db/migrations/ (session P0-16-F1).
#
# Runs INSIDE the postgres container (psql lives there; the host has none):
#   docker compose -f docker-compose.core.yml exec -T postgres sh /db/apply_migrations.sh
#
# Order: lexicographic on the YYYYMMDDHHMMSS prefix (§4.4-1). Every file is
# idempotent, so re-running the whole set is a no-op — that is the contract.
# ON_ERROR_STOP=1: a failing migration stops the run with exit != 0 (no
# half-applied silence).
set -eu

: "${POSTGRES_USER:?POSTGRES_USER is required}"
: "${POSTGRES_DB:?POSTGRES_DB is required}"

for file in /db/migrations/*.sql; do
    echo "applying: $(basename "$file")"
    psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -q -f "$file"
done

echo "migrations applied: $(ls /db/migrations/*.sql | wc -l) file(s)"
