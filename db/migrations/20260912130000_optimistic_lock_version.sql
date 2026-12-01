-- ============================================================================
-- MATS core-v2 — optimistic locking for the mutable core tables
-- (session P0-9, FIX-A6)
-- ============================================================================
-- FIX-A6 (Master-Plan §2.1): the legacy FIX-2/FIX-3 removed the optimistic
-- lock instead of repairing a NULL version. The core stack restores it
-- structurally:
--   * every mutable core table carries `version INTEGER NOT NULL DEFAULT 0`;
--   * every competing write goes through the single helper in
--     core/data/optimistic_lock.py, which conditions each statement on the
--     current version and returns the rewritten row; zero affected rows is
--     a classified conflict — never a silent lost update.
--
-- Scope: the two mutable tables that exist in the core schema at this point
-- (P0-8 core_init): system_state (§14.3 item 9) and go_live_checklist
-- (§14.3 item 8). Append-only audit tables (§11.2) receive no in-place
-- writes at all, so they carry no version column.
--
-- Idempotency (§4.4-1): ADD COLUMN IF NOT EXISTS — re-running is a no-op;
-- the DEFAULT backfills 0 on rows that predate this migration.
-- Naming (§4.4-1): YYYYMMDDHHMMSS_description.sql
-- ============================================================================

ALTER TABLE system_state
  ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 0;

ALTER TABLE go_live_checklist
  ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 0;
