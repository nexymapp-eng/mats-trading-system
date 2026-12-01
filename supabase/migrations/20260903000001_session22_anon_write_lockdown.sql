-- ============================================================
-- SESSION 22 — F21-1: ANON WRITE-GRANTS LOCKDOWN
-- Date: 2026-09-03
-- Purpose:
--   Close F21-1 (proven live in SESSION 21): role `anon` held
--   INSERT/UPDATE/DELETE/TRUNCATE (+REFERENCES/TRIGGER) on every core
--   public table. RLS blocks anon INSERT today and reduces UPDATE/DELETE
--   to zero-row no-ops, but TRUNCATE ignores RLS entirely —
--   `SET ROLE anon; TRUNCATE technical_reports;` succeeded on a fresh
--   replay (reproduced live in SESSION 22 before this migration).
--
--   Root cause (verified live, probe section F): Supabase default
--   privileges in schema `public` grant `arwdDxtm` to anon/authenticated/
--   service_role for tables created by `postgres` AND `supabase_admin`.
--   No migration in this repository grants those privileges explicitly —
--   they are inherited. Therefore this migration must (a) revoke the
--   existing table-level write grants and (b) remove them from the
--   default privileges so future tables do not re-acquire them.
--
--   Scope guard (SESSION 22 rules):
--   - anon SELECT is intentionally KEPT everywhere (Session 19 documented
--     wide anon SELECT as required for the read-only dashboard).
--   - The single remaining anon write capability required by the
--     frontend is system_alerts mark-as-read (frontend/src/hooks/useAlerts.ts
--     `update({ is_read: true })`), which is policy-restricted by
--     anon_mark_alerts_read (USING is_read=false, WITH CHECK is_read=true,
--     since 20260630000002). It is re-granted COLUMN-scoped to `is_read`
--     only, which keeps the feature working while removing all other
--     UPDATE surface. No other anon write privilege is re-granted.
--   - Functions, service_role, authenticated, and PUBLIC are untouched
--     (live probe found zero PUBLIC write grants and zero anon column
--     grants before this migration).
--
--   Idempotent: REVOKE/GRANT are no-ops when the state already matches;
--   loops and ALTER DEFAULT PRIVILEGES are safe to re-run.
-- ============================================================

-- ============================================================
-- PART 1: Revoke every table-level write privilege from anon on ALL
--         public tables. SELECT is NOT touched.
-- ============================================================
DO $$
DECLARE
    t text;
BEGIN
    FOR t IN
        SELECT tablename FROM pg_tables WHERE schemaname = 'public'
    LOOP
        EXECUTE format(
            'REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER
               ON TABLE public.%I FROM anon',
            t
        );
    END LOOP;
END $$;

-- ============================================================
-- PART 2: Clear any column-level write grants for anon (defense in
--         depth; the live inventory found none). Table-level SELECT is
--         not a column ACL, so dashboard reads are unaffected.
-- ============================================================
DO $$
DECLARE
    r record;
BEGIN
    FOR r IN
        SELECT c.relname AS table_name, a.attname AS column_name
        FROM pg_attribute a
        JOIN pg_class c ON c.oid = a.attrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public'
          AND a.attacl IS NOT NULL
          AND a.attnum > 0
          AND NOT a.attisdropped
    LOOP
        EXECUTE format(
            'REVOKE ALL PRIVILEGES ON COLUMN public.%I.%I FROM anon',
            r.table_name, r.column_name
        );
    END LOOP;
END $$;
-- ============================================================
-- PART 3: Re-grant ONLY what the dashboard genuinely needs.
--         system_alerts: UPDATE limited to the `is_read` column.
--         Row-level access remains restricted by the existing policy
--         anon_mark_alerts_read (FOR UPDATE TO anon USING (is_read=false)
--         WITH CHECK (is_read=true)) from 20260630000002.
--         PostgREST PATCH { is_read: true } keeps working; updating any
--         other column of system_alerts as anon is now denied.
-- ============================================================
GRANT UPDATE (is_read) ON TABLE public.system_alerts TO anon;

-- ============================================================
-- PART 4: Root-cause fix — stop future tables from inheriting write
--         grants. Remove the anon write entries from the default
--         privileges in schema `public` for the roles that create
--         tables here (verified in pg_default_acl before this fix:
--         both `postgres` and `supabase_admin` granted `arwdDxtm` to
--         anon). SELECT stays in the default ACL, so newly created
--         tables remain readable by the dashboard.
--
--         ALTER DEFAULT PRIVILEGES FOR ROLE x requires membership in x.
--         `postgres` (which runs migrations) always can alter its own
--         defaults; altering `supabase_admin`'s needs membership that
--         neither local nor hosted Supabase grants. Failure there is
--         therefore non-fatal: MATS tables are always created by
--         `postgres` (CLI migrations + SQL editor), so the postgres
--         entry is the one that governs future MATS tables. The
--         supabase_admin attempt is best-effort and logs a NOTICE when
--         skipped, keeping the chain replayable everywhere.
-- ============================================================
DO $$
BEGIN
    EXECUTE 'ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public
             REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER
             ON TABLES FROM anon';
EXCEPTION
    WHEN insufficient_privilege THEN
        RAISE NOTICE 'session22: could not alter default privileges for postgres (skipped)';
END $$;

DO $$
BEGIN
    IF to_regrole('supabase_admin') IS NOT NULL THEN
        EXECUTE 'ALTER DEFAULT PRIVILEGES FOR ROLE supabase_admin IN SCHEMA public
                 REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER
                 ON TABLES FROM anon';
    END IF;
EXCEPTION
    WHEN insufficient_privilege THEN
        RAISE NOTICE 'session22: cannot alter default privileges for supabase_admin (not a member) — non-fatal; MATS tables are created by postgres';
END $$;

-- ============================================================
-- PART 5: Refresh PostgREST schema cache.
-- ============================================================
NOTIFY pgrst, 'reload schema';

-- ============================================================
-- Verification queries (run manually after applying):
--   1. No table-level write privileges remain for anon:
--      SELECT tablename, privilege_type
--      FROM information_schema.role_table_grants
--      WHERE grantee = 'anon' AND table_schema = 'public'
--        AND privilege_type IN ('INSERT','UPDATE','DELETE','TRUNCATE');
--      --> 0 rows (column-level is_read on system_alerts is not a
--          table-level grant).
--   2. TRUNCATE as anon fails on every table:
--      SET ROLE anon; TRUNCATE technical_reports;  --> permission denied
--   3. Dashboard SELECT still works:
--      SET ROLE anon; SELECT count(*) FROM system_alerts;
--   4. Mark-as-read column grant exists:
--      SELECT has_column_privilege('anon', 'public.system_alerts',
--              'is_read', 'UPDATE');  --> true
--      SELECT has_table_privilege('anon', 'public.system_alerts',
--              'UPDATE');              --> false
-- ============================================================
