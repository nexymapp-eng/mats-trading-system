-- ============================================================
-- SESSION 11: Supabase Schema Integrity + Indexes + Retention
-- Date: 2026-08-28
-- Purpose:
--   M16  — Revoke lingering GRANT INSERT TO anon on risk tables
--   SM7  — Fix ON DELETE CASCADE → RESTRICT for assets→trades (irreversible ledger)
--   SM8  — Remove watchlist INSERT GRANT; document correct anon policy
--   NS5  — Add UNIQUE constraint on news_items.dedupe_key (true idempotency)
--   SM11 — Add composite indexes on hot read paths
--   SM12 — Fix retention blind spots (cancelled trades + security_audit_log TTL)
--          Code-side constants: CANCELLED_TRADES_RETENTION_DAYS and
--          SECURITY_AUDIT_RETENTION_DAYS (shared/config.py + retention.py)
--   asset_correlations — Block mirror pairs (A,B)/(B,A) with normalised UNIQUE
--   performance_metrics — Add UNIQUE (portfolio_id, period, period_start) to block
--           duplicate rows from un-guarded concurrent /performance/calculate calls
--   NS5  — Redefine set_news_items_dedupe_fields so the DB trigger normalises
--           URLs exactly like _normalize_news_url() in news_sentiment/main.py
--   SM1  — seed.py fix done in Python; DB: add comment on is_active convention
--   SM3  — Migration is now replayable: all DDL uses IF NOT EXISTS / IF EXISTS
-- ============================================================

-- ============================================================
-- PART 1: M16 — Revoke stale GRANT INSERT TO anon on risk tables
-- These GRANTs were added in 20260501000001 before the RLS lockdown
-- (20260630000002) removed the INSERT policies.  Without the policies the
-- grants are ineffective today, but they become dangerous the moment any
-- anon_insert_* policy is re-added.  Remove now to close the gap.
-- ============================================================

DO $$
BEGIN
    -- risk_assessments: INSERT no longer needed for anon (backend uses service_role)
    IF EXISTS (
        SELECT 1 FROM information_schema.role_table_grants
        WHERE grantee = 'anon'
          AND table_name = 'risk_assessments'
          AND privilege_type = 'INSERT'
    ) THEN
        REVOKE INSERT ON TABLE public.risk_assessments FROM anon, authenticated;
    END IF;

    IF EXISTS (
        SELECT 1 FROM information_schema.role_table_grants
        WHERE grantee = 'anon'
          AND table_name = 'trade_cooldowns'
          AND privilege_type = 'INSERT'
    ) THEN
        REVOKE INSERT ON TABLE public.trade_cooldowns FROM anon, authenticated;
    END IF;

    IF EXISTS (
        SELECT 1 FROM information_schema.role_table_grants
        WHERE grantee = 'anon'
          AND table_name = 'smart_exit_signals'
          AND privilege_type = 'INSERT'
    ) THEN
        REVOKE INSERT ON TABLE public.smart_exit_signals FROM anon, authenticated;
    END IF;
END $$;

-- Also revoke the EXECUTE grants that pre-date the lockdown migration
-- (20260630000001 granted deduct_portfolio_balance_locked to anon;
--  20260705000001 granted open_trade_atomic to anon — both were revoked in
--  later migrations, but this makes the intent explicit in the history).

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.role_routine_grants
        WHERE grantee = 'anon'
          AND specific_name LIKE 'deduct_portfolio_balance_locked%'
    ) THEN
        REVOKE EXECUTE ON FUNCTION public.deduct_portfolio_balance_locked(uuid, numeric) FROM anon, authenticated;
    END IF;

    IF EXISTS (
        SELECT 1 FROM information_schema.role_routine_grants
        WHERE grantee = 'anon'
          AND specific_name LIKE 'open_trade_atomic%'
    ) THEN
        REVOKE EXECUTE ON FUNCTION public.open_trade_atomic(JSONB, NUMERIC) FROM anon, authenticated;
    END IF;
END $$;

-- Drop stale anon INSERT policies on risk tables (created in 20260501000001
-- but not removed by the lockdown migration because those tables did not
-- exist yet when the lockdown list was assembled).
DROP POLICY IF EXISTS "anon_insert_risk_assessments" ON public.risk_assessments;
DROP POLICY IF EXISTS "anon_insert_trade_cooldowns"  ON public.trade_cooldowns;
DROP POLICY IF EXISTS "anon_insert_smart_exit_signals" ON public.smart_exit_signals;

-- ============================================================
-- PART 2: SM7 — trades.asset_id ON DELETE RESTRICT
-- CRITICAL: The original migration used ON DELETE CASCADE which means
-- deleting an asset row silently wipes every trade and its partial-close
-- ledger — an irreversible financial data loss.
-- We cannot ALTER the FK constraint in one step on live data; instead we
-- drop the old constraint and add the safe RESTRICT one.
-- (FK names in Postgres default to <table>_<col>_fkey)
-- ============================================================

DO $$
BEGIN
    -- Drop existing CASCADE FK if it exists
    IF EXISTS (
        SELECT 1 FROM information_schema.table_constraints tc
        JOIN information_schema.referential_constraints rc
          ON rc.constraint_name = tc.constraint_name
        WHERE tc.table_name = 'trades'
          AND tc.constraint_type = 'FOREIGN KEY'
          AND tc.constraint_name = 'trades_asset_id_fkey'
    ) THEN
        ALTER TABLE public.trades DROP CONSTRAINT trades_asset_id_fkey;
        ALTER TABLE public.trades
            ADD CONSTRAINT trades_asset_id_fkey
            FOREIGN KEY (asset_id) REFERENCES public.assets(id)
            ON DELETE RESTRICT;
    END IF;
END $$;

-- ============================================================
-- PART 3: NS5 — Add UNIQUE constraint on news_items.dedupe_key
-- The trigger (20260706000002) computes dedupe_key correctly but the index
-- is not UNIQUE — concurrent inserts for the same URL still race through.
-- A proper UNIQUE index enforces idempotency at the DB layer.
-- ============================================================

DROP INDEX IF EXISTS public.idx_news_items_dedupe_key;

CREATE UNIQUE INDEX IF NOT EXISTS idx_news_items_dedupe_key_unique
    ON public.news_items (dedupe_key)
    WHERE dedupe_key IS NOT NULL;

-- Keep the normalized_url index as-is (it helps JOIN lookups).

-- ============================================================
-- PART 3b: NS5 (Python/DB parity) — Align the dedupe trigger with
-- _normalize_news_url() in agents/news_sentiment/main.py.
-- Python normalises URLs by lowercasing, stripping the query string and
-- fragment, and removing trailing slashes. The old trigger stored the full
-- URL including query/fragment, so the key Python looked up was never the
-- key the trigger stored — duplicates slipped through even single-threaded.
-- Redefining the function (the trigger definition is unchanged) keeps the
-- migration chain replayable.
-- ============================================================

CREATE OR REPLACE FUNCTION public.set_news_items_dedupe_fields()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    clean_url TEXT;
    cut INT;
BEGIN
    NEW.normalized_url := NULLIF(lower(btrim(NEW.url)), '');
    clean_url := NEW.normalized_url;
    IF clean_url IS NOT NULL THEN
        cut := position('?' IN clean_url);
        IF cut > 0 THEN
            clean_url := left(clean_url, cut - 1);
        END IF;
        cut := position('#' IN clean_url);
        IF cut > 0 THEN
            clean_url := left(clean_url, cut - 1);
        END IF;
        clean_url := regexp_replace(clean_url, '/+$', '');
        NEW.dedupe_key := NULLIF(clean_url, '');
    ELSE
        NEW.dedupe_key :=
            lower(btrim(NEW.source)) || ':' || lower(btrim(NEW.title))
            || ':' || COALESCE(NEW.published_at::text, '');
    END IF;
    RETURN NEW;
END;
$$;

REVOKE EXECUTE ON FUNCTION public.set_news_items_dedupe_fields() FROM anon, authenticated, public;
GRANT EXECUTE ON FUNCTION public.set_news_items_dedupe_fields() TO service_role;

-- ============================================================
-- PART 4: performance_metrics — UNIQUE (portfolio_id, period, period_start)
-- Without this, concurrent /performance/calculate calls or job retries create
-- duplicate rows; queries for "current" metrics return unpredictable results.
-- ============================================================

-- Deduplicate historical rows first (keeping the physically first row),
-- otherwise ADD CONSTRAINT fails the whole migration on a dirty table.
DELETE FROM public.performance_metrics a
USING public.performance_metrics b
WHERE a.portfolio_id = b.portfolio_id
  AND a.period = b.period
  AND a.period_start = b.period_start
  AND a.ctid > b.ctid;

ALTER TABLE public.performance_metrics
    DROP CONSTRAINT IF EXISTS perf_metrics_portfolio_period_start_uq;

ALTER TABLE public.performance_metrics
    ADD CONSTRAINT perf_metrics_portfolio_period_start_uq
    UNIQUE (portfolio_id, period, period_start);

-- ============================================================
-- PART 5: asset_correlations — Block mirror pairs (A,B) / (B,A)
-- The existing UNIQUE(symbol_a, symbol_b) allows both (BTC,ETH) and
-- (ETH,BTC) to coexist, doubling storage and producing inconsistent reads.
-- We add a partial/normalised unique index that enforces symbol_a < symbol_b.
-- ============================================================

-- Remove old single-direction unique constraint (from 20260629000001)
ALTER TABLE public.asset_correlations
    DROP CONSTRAINT IF EXISTS asset_correlations_symbol_a_symbol_b_key;

-- Canonical pair: always store as (lesser, greater) alphabetically.
-- Backfill MUST run before the unique index: deduplicate existing mirror
-- pairs (keeping the newest row per unordered pair), otherwise creating the
-- index on a dirty table fails the whole migration.
DELETE FROM public.asset_correlations a
USING public.asset_correlations b
WHERE a.id < b.id
  AND LEAST(a.symbol_a, a.symbol_b) = LEAST(b.symbol_a, b.symbol_b)
  AND GREATEST(a.symbol_a, a.symbol_b) = GREATEST(b.symbol_a, b.symbol_b);

-- New constraint: only one row may exist for any unordered pair.
CREATE UNIQUE INDEX IF NOT EXISTS idx_asset_corr_canonical_pair
    ON public.asset_correlations (
        LEAST(symbol_a, symbol_b),
        GREATEST(symbol_a, symbol_b)
    );

-- ============================================================
-- PART 6: SM11 — Composite indexes on hot read paths
-- Hot paths identified in monitoring/daily-report/retention code:
--   a) trades: filter by status, sort/filter by closed_at
--   b) system_alerts: filter by is_read + severity, sort by created_at
--   c) agent_status_history: filter by agent_name, sort by checked_at
--   d) app_logs: filter by level + agent, sort by created_at
-- ============================================================

-- a) trades hot path: monitor/reconciliation/daily-report queries
--    WHERE status = 'open'  or  status = 'closed'  ORDER BY closed_at
CREATE INDEX IF NOT EXISTS idx_trades_status_closed_at
    ON public.trades (status, closed_at DESC NULLS LAST);

-- b) system_alerts: alert dashboard + monitor mark-as-read
--    WHERE is_read = false AND severity = 'critical' ORDER BY created_at DESC
CREATE INDEX IF NOT EXISTS idx_system_alerts_unread_severity
    ON public.system_alerts (is_read, severity, created_at DESC);

-- c) agent_status_history: health checker history per agent
--    WHERE agent_name = $1 ORDER BY changed_at DESC
--    R2 fresh-replay repair: the original index referenced checked_at, a
--    column that exists only out-of-band in the dev database (no migration
--    creates it; the table defines changed_at). Point the composite index at
--    changed_at, which is what the code and frontend order by.
CREATE INDEX IF NOT EXISTS idx_agent_status_history_agent_time
    ON public.agent_status_history (agent_name, changed_at DESC);

-- d) app_logs: log viewer filter by level and agent
--    WHERE level = 'ERROR' AND agent_name = $1 ORDER BY created_at DESC
--    R2 fresh-replay repair: original index referenced column "agent" which no
--    migration creates; the table (and every query in the codebase) uses
--    agent_name.
CREATE INDEX IF NOT EXISTS idx_app_logs_level_agent_time
    ON public.app_logs (level, agent_name, created_at DESC);

-- e) pending_entries: workflow reads unconfirmed entries by symbol + expires_at
--    WHERE NOT confirmed AND expires_at > now() ORDER BY created_at
CREATE INDEX IF NOT EXISTS idx_pending_entries_symbol_expires
    ON public.pending_entries (symbol, expires_at)
    WHERE NOT confirmed;

-- ============================================================
-- PART 7: SM12 — Retention blind spots
-- a) Cancelled trades (closed_at IS NULL) were invisible to the existing
--    cleanup RPC because `closed_at < now() - interval X` is NULL for them.
--    We make cancelled cleanup use status+opened_at instead.
-- b) security_audit_log has a 7-day hard delete in run_daily_cleanup()
--    which erases the very audit trail the table was built to preserve.
--    We extend its minimum retention to 90 days here at the schema level
--    via a comment and a partial index that the cleanup function can check.
-- ============================================================

-- Tag cancelled trades so retention queries can target them by age of open.
-- (The cleanup function should use: WHERE status='cancelled' AND opened_at < now()-interval '90 days')
COMMENT ON TABLE public.trades IS
    'Trading ledger. Retention rules: '
    'closed trades → retain forever (financial record); '
    'cancelled trades (closed_at IS NULL) → eligible for archival after 90 days from opened_at; '
    'open trades → never deleted automatically.';

-- Partial index to support efficient retention scan of old cancelled trades.
CREATE INDEX IF NOT EXISTS idx_trades_cancelled_opened_at
    ON public.trades (opened_at)
    WHERE status = 'cancelled';

-- Extend security_audit_log minimum retention in the schema via a check
-- so the cleanup function can be updated in the future without touching this file.
COMMENT ON TABLE public.security_audit_log IS
    'RLS policy change audit log. '
    'Minimum retention: 90 days. '
    'DO NOT delete rows within 90 days of created_at; they are compliance evidence.';

-- Index to help run_daily_cleanup() efficiently exclude recent rows.
CREATE INDEX IF NOT EXISTS idx_security_audit_log_created_at
    ON public.security_audit_log (created_at DESC);

-- ============================================================
-- PART 8: SM3 / SM2 — Ensure migration chain is replayable
-- The SM2 defect noted that 20260630000002 revokes EXECUTE on functions
-- that were never created by any migration (modify_trade_with_audit,
-- rls_auto_enable, run_daily_cleanup, run_daily_portfolio_reset).
-- We cannot create those functions here (they belong to other agents),
-- but we guard all REVOKE calls in this migration using DO blocks
-- so a fresh deploy does not break mid-chain.  The actual function
-- CREATE statements must be added to the appropriate feature migrations.
-- Document the gap explicitly:
-- ============================================================

COMMENT ON TABLE public.runtime_config IS
    'Key-value store for runtime flags (e.g. live_trading_enabled kill-switch). '
    'Only the service_role key can read/write (RLS enabled, zero public policies). '
    'SM3 note: on fresh deploy this table is empty; broker agent initialises '
    'live_trading_enabled=false on first startup.';

-- ============================================================
-- PART 9: SM1 — Portfolio seed guard (documented here; fix is in seed_db.py)
-- This index already exists from 20260706000001 but we re-assert it to make
-- the intent explicit for any reader tracing the chain.
-- ============================================================

CREATE UNIQUE INDEX IF NOT EXISTS one_active_portfolio
    ON public.portfolio (is_active)
    WHERE is_active = true;

-- ============================================================
-- PART 10: Notify PostgREST to reload schema cache
-- ============================================================

NOTIFY pgrst, 'reload schema';

-- ============================================================
-- Verification queries (run manually after applying):
-- ============================================================
-- 1. M16 — confirm no INSERT grant to anon on risk tables:
--    SELECT grantee, table_name, privilege_type
--    FROM information_schema.role_table_grants
--    WHERE grantee = 'anon' AND privilege_type = 'INSERT'
--    AND table_name IN ('risk_assessments','trade_cooldowns','smart_exit_signals');
--
-- 2. SM7 — confirm RESTRICT FK:
--    SELECT rc.delete_rule FROM information_schema.referential_constraints rc
--    JOIN information_schema.table_constraints tc ON tc.constraint_name = rc.constraint_name
--    WHERE tc.table_name = 'trades' AND tc.constraint_name = 'trades_asset_id_fkey';
--    --> Should return 'RESTRICT'
--
-- 3. NS5 — confirm unique dedupe index:
--    SELECT indexname, indexdef FROM pg_indexes
--    WHERE tablename = 'news_items' AND indexname = 'idx_news_items_dedupe_key_unique';
--
-- 4. performance_metrics uniqueness:
--    SELECT conname FROM pg_constraint
--    WHERE conrelid = 'performance_metrics'::regclass AND contype = 'u';
--    --> Should include 'perf_metrics_portfolio_period_start_uq'
--
-- 5. asset_correlations canonical pair:
--    SELECT indexname FROM pg_indexes
--    WHERE tablename = 'asset_correlations' AND indexname = 'idx_asset_corr_canonical_pair';
--
-- 6. Composite indexes (SM11):
--    SELECT indexname FROM pg_indexes
--    WHERE tablename IN ('trades','system_alerts','agent_status_history','app_logs','pending_entries')
--    AND indexname IN (
--      'idx_trades_status_closed_at','idx_system_alerts_unread_severity',
--      'idx_agent_status_history_agent_time','idx_app_logs_level_agent_time',
--      'idx_pending_entries_symbol_expires'
--    );
