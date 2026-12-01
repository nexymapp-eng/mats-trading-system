# db/ — migrations of the new core-v2 stack

Holds the SQL migrations of the new single-kernel stack (local Postgres 16
via `docker-compose.core.yml`). This directory is the **only** migration
home of the new stack; the legacy `supabase/migrations/` tree belongs to the
old agent stack and must not be touched, renamed, or extended.

## Policy (execution plan §4.4, session P0-8 / FIX-A5)

1. Naming: `YYYYMMDDHHMMSS_description.sql`. One file per schema change,
   never edit an already-applied migration.
2. Idempotent only: `IF NOT EXISTS` / `IF EXISTS`; re-running a migration
   must be a no-op.
3. Security contract (FIX-A5): no unauthenticated role, no privileges,
   no row-level exception paths — the token gate is enforced structurally
   by `core/data/tests/test_core_init_migration.py` (comments included,
   per MEM-026: doc comments match gates too).
4. Every new table is created in a migration in the same session that
   introduces it, and documented in Master-Plan §14.3 terms.

## Order so far

| Migration | Session | Contents |
|-----------|---------|----------|
| `20260912120000_core_init.sql` | P0-8 | `go_live_checklist` (§14.3-8) + `system_state` (§14.3-9) |
| `20260912130000_optimistic_lock_version.sql` | P0-9 | `version` column on the two mutable tables (FIX-A6) |
| `20260912140000_shariah_reviews.sql` | P0-12 | `shariah_reviews` (§14.3-5) + the §7.5 seed (R8) |
| `20260913000000_ai_advisory_log.sql` | P0-13 | `ai_advisory_log` (§14.3-6, reporting-only — FIX-A9) |
| `20260914150000_audit_append_only.sql` | P0-16-F1 | the application role `mats_app` + DB-enforced append-only on the nine §4.4-2 audit tables (closes REVIEW-2026-09-14 CRITICAL #2) |

## Roles: the kernel never connects as the owner (P0-16-F1)

`20260914150000_audit_append_only.sql` creates a **non-owner login role,
`mats_app`**, whose ACLs the database itself enforces:

| Object | `mats_app` may | may NOT |
|--------|----------------|---------|
| the nine audit tables (§4.4-2) + `ai_advisory_log` | `SELECT`, `INSERT` | `UPDATE`, `DELETE`, `TRUNCATE` |
| `system_state`, `go_live_checklist` (mutable, §7.6/optimistic gate) | `SELECT`, `INSERT`, `UPDATE` | `DELETE`, `TRUNCATE` |
| schema `public` | `USAGE` | `CREATE` |

A table created later by the migration-owning role inherits the same
default ACL, so the eight audit tables that do not exist yet (orders →
P2-4, settlement_lots → P2-6, …) arrive already protected. The rule is
therefore a property of the database, not a sentence in a comment.

The role's password is **never** in a tracked file (H2): it is provisioned
inside the container from `$POSTGRES_APP_PASSWORD` (un-tracked `.env`) by
`db/bootstrap_app_role.sh`.

## Operating the local stack

```sh
# 1) bring the stack up (postgres publishes NO ports by design)
docker compose -f docker-compose.core.yml up -d --build

# 2) apply every migration (idempotent; runs inside the postgres container)
docker compose -f docker-compose.core.yml exec -T postgres sh /db/apply_migrations.sh

# 3) give the application role its password (from .env; never printed)
docker compose -f docker-compose.core.yml exec -T postgres sh /db/bootstrap_app_role.sh
```

### Running the live gate

`core/data/tests/test_audit_append_only_live.py` proves the append-only ACLs
against a real server. Because Postgres publishes no port, it runs on the
compose network with the owner DSN injected:

```sh
docker run --rm --network <project>_default \
  -e MATS_TEST_OWNER_DSN="postgresql://<owner>:<pw>@postgres:5432/<db>" \
  -v "$PWD:/app:ro" -w /app python:3.12-slim \
  sh -c "pip install -q pytest PyYAML pydantic 'psycopg[binary]' && \
         python -m pytest core/data/tests -m integration -q -p no:cacheprovider"
```

The gate is deselected by default (`-m "not integration"` in
`pyproject.toml`). A missing DSN is a hard failure, not a skip: a skipped
privilege gate is exactly how the append-only hole lived for two sessions
(REVIEW-2026-09-14 §6-2). The session drill that ran it lives in
`docs/agent-artifacts/P0-16-F1/`.
