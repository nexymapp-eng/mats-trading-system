-- ============================================================================
-- MATS core-v2 — audit-trail append-only enforcement at the DB level
-- (session P0-16-F1; closes REVIEW-2026-09-14 CRITICAL #2 / debt-ledger 148)
-- ============================================================================
-- Governing text (§4.4-2, verbatim): "جداول التدقيق (§11.2: decisions_log,
-- orders, order_fills, settlement_lots, risk_events, manual_actions,
-- experiments_log, shariah_reviews, decision_parity_log) append-only:
-- صلاحيات DB تمنع UPDATE/DELETE عليها فعلياً، والتصحيح بسجل جديد يشير للأصل."
-- Plus R6 (constitution) and §11.2's own closing rule ("لا UPDATE ولا DELETE
-- على هذه الجداول (صلاحيات DB تمنعها فعلياً)").
--
-- Why this file exists: until now the core stack connected as the table OWNER
-- (POSTGRES_USER) and carried no roles at all — a live drill updated 10 rows
-- and deleted them from shariah_reviews. The append-only rule was a promise in
-- a comment, not a property of the database. This migration makes it a
-- property: a NON-OWNER application role (`mats_app`) whose ACLs withhold
-- UPDATE/DELETE/TRUNCATE on every audit table — present and future.
--
-- Statements here are idempotent (§4.4-1): DO-block role check, GRANT/REVOKE
-- are idempotent by definition, and ALTER DEFAULT PRIVILEGES replaces the
-- stored default-ACL entries. Re-running is a no-op.
--
-- Not in this file (deliberately): no table DDL. The remaining audit tables
-- are created by their owning sessions (orders → P2-4, settlement_lots →
-- P2-6, decision_parity_log → P4-1, experiments_log → P1-5, decisions_log /
-- risk_events / manual_actions → their decision-path sessions). The
-- default-privileges block below is what protects them from the moment they
-- are created by the same migration-owning role — that is the point.
--
-- Role password: NOT here (H2 — no secrets in tracked files). The login
-- password is provisioned out-of-band by db/bootstrap_app_role.sh from
-- $POSTGRES_APP_PASSWORD (see db/README.md).
-- ============================================================================

-- ── 1) the non-owner application role ──────────────────────────────────────
-- Least privilege: login only. No SUPERUSER (would bypass every ACL below),
-- no CREATEDB/CREATEROLE, no BYPASSRLS, no INHERIT (it inherits nothing).
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mats_app') THEN
        CREATE ROLE mats_app
            LOGIN
            NOSUPERUSER
            NOCREATEDB
            NOCREATEROLE
            NOINHERIT
            NOBYPASSRLS;
    END IF;
END
$$;

-- It may use the public schema, but never create objects in it.
GRANT USAGE ON SCHEMA public TO mats_app;
REVOKE CREATE ON SCHEMA public FROM mats_app;

-- ── 2) the nine §11.2/§4.4-2 audit tables ─────────────────────────────────
-- Append-only means exactly: SELECT + INSERT allowed, UPDATE/DELETE/TRUNCATE
-- withheld. Loop covers whichever of the nine already exist; the default-ACL
-- block (3) covers the rest the moment they are created.
DO $$
DECLARE
    audit_table text;
BEGIN
    FOREACH audit_table IN ARRAY ARRAY[
        'decisions_log',
        'orders',
        'order_fills',
        'settlement_lots',
        'risk_events',
        'manual_actions',
        'experiments_log',
        'shariah_reviews',
        'decision_parity_log'
    ]
    LOOP
        IF to_regclass(format('public.%I', audit_table)) IS NOT NULL THEN
            EXECUTE format(
                'GRANT SELECT, INSERT ON TABLE public.%I TO mats_app',
                audit_table
            );
            EXECUTE format(
                'REVOKE UPDATE, DELETE, TRUNCATE ON TABLE public.%I FROM mats_app',
                audit_table
            );
        END IF;
    END LOOP;
END
$$;

-- ai_advisory_log: not one of the nine, same class — its own migration
-- declares it "Append-only per §11.2" (P0-13, FIX-A9) and core/advisor/
-- inserts only. Withholding the same three privileges closes an identical
-- hole for the ledger the advisor writes.
DO $$
BEGIN
    IF to_regclass('public.ai_advisory_log') IS NOT NULL THEN
        GRANT SELECT, INSERT ON TABLE public.ai_advisory_log TO mats_app;
        REVOKE UPDATE, DELETE, TRUNCATE ON TABLE public.ai_advisory_log
            FROM mats_app;
    END IF;
END
$$;

-- ── 3) every audit table created later ────────────────────────────────────
-- Default privileges for tables created by the role that runs migrations
-- (the owner). Order matters: the GRANT, then the REVOKE — the stored
-- default-ACL entry keeps UPDATE/DELETE withheld from mats_app.
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT SELECT, INSERT ON TABLES TO mats_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    REVOKE UPDATE, DELETE, TRUNCATE ON TABLES FROM mats_app;

-- ── 4) the two mutable state tables (NOT append-only by design) ───────────
-- system_state carries trading_halt/eod_flat_confirmed_date and is UPDATEd
-- through the P0-9 optimistic gate; go_live_checklist and system_state are
-- both written in place (versioned). They need UPDATE — but no DELETE: no
-- DELETE path exists anywhere in core/ (grep-verified in the session) and the
-- halt row must never be removable by the application (R9).
GRANT SELECT, INSERT, UPDATE ON TABLE system_state TO mats_app;
REVOKE DELETE, TRUNCATE ON TABLE system_state FROM mats_app;

GRANT SELECT, INSERT, UPDATE ON TABLE go_live_checklist TO mats_app;
REVOKE DELETE, TRUNCATE ON TABLE go_live_checklist FROM mats_app;

ALTER DEFAULT PRIVILEGES IN SCHEMA public
    REVOKE DELETE, TRUNCATE ON TABLES FROM mats_app;

-- ============================================================================
-- Verification (live, behavioral — never the text of this file): the session
-- test core/data/tests/test_audit_append_only_live.py opens a real connection,
-- SET ROLE mats_app, and asserts UPDATE/DELETE are refused on all nine tables
-- while INSERT/SELECT are accepted. Reviewed evidence:
-- docs/agent-artifacts/P0-16-F1/audit-append-only-live.txt
-- ============================================================================
