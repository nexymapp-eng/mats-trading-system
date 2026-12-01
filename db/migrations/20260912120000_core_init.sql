-- ============================================================================
-- MATS core-v2 — first migration of the new stack (session P0-8, FIX-A5)
-- ============================================================================
-- Scope: the two bootstrap tables of the core schema, verbatim from the
-- Master-Plan §14.3 (items 8 and 9), applied to the compose-internal
-- postgres:16-alpine service (§14.4 — no published ports).
--
-- Security contract (FIX-A5, R5): this stack exposes no unauthenticated
-- database surface at all — no extra roles, no privileges, no row-level
-- exception paths. The database answers only inside the compose network;
-- the dashboard reads through the core API (API_KEY_INTERNAL), never
-- directly from the database.
--
-- Idempotency (§4.4-1): IF NOT EXISTS everywhere — re-running is a no-op.
-- Naming (§4.4-1): YYYYMMDDHHMMSS_description.sql
-- ============================================================================

-- §14.3 (8) go-live readiness card §13 (boot-time gate — FIX-C7)
CREATE TABLE IF NOT EXISTS go_live_checklist (
  item_no SMALLINT PRIMARY KEY,
  domain TEXT NOT NULL,
  priority TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('PASS', 'FAIL', 'PENDING', 'FROZEN')),
  evidence_url TEXT,
  params_version TEXT,
  checked_at TIMESTAMPTZ,
  checked_by TEXT
);

-- §14.3 (9) system state (trading_halt survives restart — §7.6 / FIX-C3)
CREATE TABLE IF NOT EXISTS system_state (
  key TEXT PRIMARY KEY,  -- trading_halt / eod_flat_confirmed_date / heartbeat_at
  value JSONB NOT NULL,
  updated_at TIMESTAMPTZ DEFAULT now()
);
