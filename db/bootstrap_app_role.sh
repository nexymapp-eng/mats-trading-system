#!/bin/sh
# MATS core-v2 — provision the application role's login password
# (session P0-16-F1).
#
# The password is NEVER written into a tracked file (H2): it arrives through
# the container environment ($POSTGRES_APP_PASSWORD, from the un-tracked
# .env) and is passed to psql as a variable, not interpolated into the shell
# command line. Runs INSIDE the postgres container:
#   docker compose -f docker-compose.core.yml exec -T postgres sh /db/bootstrap_app_role.sh
#
# The role itself (mats_app: LOGIN, NOSUPERUSER, no object creation) and its
# ACLs are created by db/migrations/20260914150000_audit_append_only.sql;
# this script only hands it the credential the core's DATABASE_URL uses.
set -eu

: "${POSTGRES_APP_PASSWORD:?POSTGRES_APP_PASSWORD is required (set it in .env)}"
: "${POSTGRES_USER:?POSTGRES_USER is required}"
: "${POSTGRES_DB:?POSTGRES_DB is required}"

psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
    -v app_pw="$POSTGRES_APP_PASSWORD" <<'SQL' >/dev/null
ALTER ROLE mats_app WITH PASSWORD :'app_pw';
SQL

echo "mats_app password provisioned (value never printed)"
