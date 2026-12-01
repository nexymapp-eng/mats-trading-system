-- ============================================================
-- Phase 3: RLS Security Full Fix
-- Lock down ALL tables with over-permissive RLS policies
-- Date: 2026-06-30
-- ============================================================
-- Context:
--   Backend (Python agents) uses service_role key which BYPASSES RLS entirely.
--   Frontend (Next.js dashboard) uses anon key and needs:
--     - SELECT on all tables (read-only dashboard)
--     - INSERT on watchlist (add assets)
--     - UPDATE on system_alerts (mark as read, restricted)
--   All other anon INSERT/UPDATE/DELETE policies are unnecessary and dangerous.
--   All service_role policies are dead code (service_role bypasses RLS).
-- ============================================================

-- ============================================================
-- PART 1: Fix anon_all FOR ALL USING(true) tables
-- Replace with SELECT-only policies
-- ============================================================

DROP POLICY IF EXISTS "anon_all" ON pending_entries;
CREATE POLICY "anon_select_pending_entries" ON pending_entries
  FOR SELECT TO anon USING (true);

DROP POLICY IF EXISTS "anon_all" ON strategy_recommendations;
CREATE POLICY "anon_select_strategy_recommendations" ON strategy_recommendations
  FOR SELECT TO anon USING (true);

-- ============================================================
-- PART 2: Drop ALL anon DELETE policies
-- Backend uses service_role (bypasses RLS); frontend has no DELETE needs
-- ============================================================

DROP POLICY IF EXISTS "anon_delete_agent_status" ON agent_status;
DROP POLICY IF EXISTS "anon_delete_agent_status_history" ON agent_status_history;
DROP POLICY IF EXISTS "anon_delete_ai_response_cache" ON ai_response_cache;
DROP POLICY IF EXISTS "anon_delete_assets" ON assets;
DROP POLICY IF EXISTS "anon_delete_funding_rate" ON funding_rate_cache;
DROP POLICY IF EXISTS "anon_delete_news_items" ON news_items;
DROP POLICY IF EXISTS "anon_delete_ohlcv_cache" ON ohlcv_cache;
DROP POLICY IF EXISTS "anon_delete_performance_metrics" ON performance_metrics;
DROP POLICY IF EXISTS "anon_delete_portfolio" ON portfolio;
DROP POLICY IF EXISTS "anon_delete_sentiment_reports" ON sentiment_reports;
DROP POLICY IF EXISTS "anon_delete_shariah_classifications" ON shariah_classifications;
DROP POLICY IF EXISTS "anon_delete_system_alerts" ON system_alerts;
DROP POLICY IF EXISTS "anon_delete_technical_reports" ON technical_reports;
DROP POLICY IF EXISTS "anon_delete_trades" ON trades;
DROP POLICY IF EXISTS "anon_delete_watchlist" ON watchlist;

-- ============================================================
-- PART 3: Drop ALL anon UPDATE policies except system_alerts
-- system_alerts gets a restrictive mark-as-read-only policy
-- ============================================================

DROP POLICY IF EXISTS "anon_update_agent_status" ON agent_status;
DROP POLICY IF EXISTS "anon_update_agent_status_history" ON agent_status_history;
DROP POLICY IF EXISTS "anon_update_asset_correlations" ON asset_correlations;
DROP POLICY IF EXISTS "anon_update_assets" ON assets;
DROP POLICY IF EXISTS "anon_update_funding_rate" ON funding_rate_cache;
DROP POLICY IF EXISTS "anon_update_portfolio" ON portfolio;
DROP POLICY IF EXISTS "anon_update_shariah_classifications" ON shariah_classifications;
DO $$ BEGIN
  -- F11-2 companion: trade_partial_closes is created only later
  -- (20260727000001), so guard the DROP to keep fresh replay safe.
  IF to_regclass('public.trade_partial_closes') IS NOT NULL THEN
    DROP POLICY IF EXISTS "anon_update_partial_closes" ON trade_partial_closes;
  END IF;
END $$;
DROP POLICY IF EXISTS "anon_update_trades" ON trades;
DROP POLICY IF EXISTS "anon_update_watchlist" ON watchlist;

-- system_alerts: Replace wide-open UPDATE with restrictive mark-as-read policy
-- USING(is_read = false): only unread alerts are visible for UPDATE
-- WITH CHECK (is_read = true): the result must have is_read = true
DROP POLICY IF EXISTS "anon_update_system_alerts" ON system_alerts;
CREATE POLICY "anon_mark_alerts_read" ON system_alerts
  FOR UPDATE TO anon
  USING (is_read = false)
  WITH CHECK (is_read = true);

-- ============================================================
-- PART 4: Drop ALL anon INSERT policies except watchlist
-- Backend uses service_role (bypasses RLS); frontend only INSERTs to watchlist
-- ============================================================

DROP POLICY IF EXISTS "anon_insert_agent_status" ON agent_status;
DROP POLICY IF EXISTS "anon_insert_agent_status_history" ON agent_status_history;
DROP POLICY IF EXISTS "anon_insert_ai_response_cache" ON ai_response_cache;
DROP POLICY IF EXISTS "anon_insert_api_access_log" ON api_access_log;
DROP POLICY IF EXISTS "anon_insert_app_logs" ON app_logs;
DROP POLICY IF EXISTS "anon_insert_asset_correlations" ON asset_correlations;
DROP POLICY IF EXISTS "anon_insert_assets" ON assets;
DROP POLICY IF EXISTS "anon_insert_funding_rate" ON funding_rate_cache;
DROP POLICY IF EXISTS "anon_insert_mtf" ON mtf_reports;
DROP POLICY IF EXISTS "anon_insert_news_items" ON news_items;
DROP POLICY IF EXISTS "anon_insert_ohlcv_cache" ON ohlcv_cache;
DROP POLICY IF EXISTS "anon_insert_performance_metrics" ON performance_metrics;
DROP POLICY IF EXISTS "anon_insert_portfolio" ON portfolio;
DROP POLICY IF EXISTS "anon_insert_risk_assessments" ON risk_assessments;
DROP POLICY IF EXISTS "anon_insert_sentiment_reports" ON sentiment_reports;
DROP POLICY IF EXISTS "anon_insert_shariah_classifications" ON shariah_classifications;
DROP POLICY IF EXISTS "anon_insert_smart_exit_signals" ON smart_exit_signals;
DROP POLICY IF EXISTS "anon_insert_system_alerts" ON system_alerts;
DROP POLICY IF EXISTS "anon_insert_technical_reports" ON technical_reports;
DROP POLICY IF EXISTS "anon_insert_trade_cooldowns" ON trade_cooldowns;
DROP POLICY IF EXISTS "anon_insert_modifications" ON trade_modifications;
DO $$ BEGIN
  -- F11-2 companion: guarded like anon_update_partial_closes above.
  IF to_regclass('public.trade_partial_closes') IS NOT NULL THEN
    DROP POLICY IF EXISTS "anon_insert_partial_closes" ON trade_partial_closes;
  END IF;
END $$;
DROP POLICY IF EXISTS "anon_insert_trades" ON trades;

-- ============================================================
-- PART 5: Drop ALL redundant service_role policies
-- service_role bypasses RLS automatically — these are dead code
-- ============================================================

DROP POLICY IF EXISTS "Service role full access" ON agent_status;
DROP POLICY IF EXISTS "Service role full access" ON agent_status_history;
DROP POLICY IF EXISTS "Service role full access" ON ai_response_cache;
DROP POLICY IF EXISTS "Service role full access" ON app_logs;
DROP POLICY IF EXISTS "service_all_asset_correlations" ON asset_correlations;
DROP POLICY IF EXISTS "Service role full access" ON assets;
DROP POLICY IF EXISTS "Service role full access" ON news_items;
DROP POLICY IF EXISTS "Service role full access" ON ohlcv_cache;
DROP POLICY IF EXISTS "Service role full access" ON performance_metrics;
DROP POLICY IF EXISTS "Service role full access" ON portfolio;
DROP POLICY IF EXISTS "Service role full access" ON risk_assessments;
DROP POLICY IF EXISTS "Service role full access" ON sentiment_reports;
DROP POLICY IF EXISTS "Service role full access" ON shariah_classifications;
DROP POLICY IF EXISTS "Service role full access" ON smart_exit_signals;
DROP POLICY IF EXISTS "Service role full access" ON system_alerts;
DROP POLICY IF EXISTS "Service role full access" ON technical_reports;
DROP POLICY IF EXISTS "Service role full access" ON trade_cooldowns;
DROP POLICY IF EXISTS "Service role full access" ON trades;
DROP POLICY IF EXISTS "Service role full access" ON watchlist;

-- ============================================================
-- PART 6: Create security_audit_log table
-- Tracks future RLS policy changes for audit trail
-- ============================================================

CREATE TABLE IF NOT EXISTS public.security_audit_log (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  table_name text NOT NULL,
  action text NOT NULL CHECK (action IN ('policy_created', 'policy_dropped', 'policy_modified', 'rls_enabled', 'rls_disabled', 'baseline')),
  policy_name text,
  details jsonb DEFAULT '{}'::jsonb,
  changed_by text DEFAULT 'system',
  created_at timestamptz DEFAULT now()
);

ALTER TABLE public.security_audit_log ENABLE ROW LEVEL SECURITY;
-- No anon policies = locked down. Only service_role can access (bypasses RLS).

-- Insert baseline record documenting this migration
INSERT INTO public.security_audit_log (table_name, action, policy_name, details, changed_by)
VALUES (
  'ALL TABLES',
  'baseline',
  'Phase 3 RLS Lockdown',
  jsonb_build_object(
    'migration', '20260630000002_lockdown_rls_policies',
    'date', '2026-06-30',
    'changes', jsonb_build_array(
      'Dropped anon_all FOR ALL on pending_entries and strategy_recommendations',
      'Dropped all anon DELETE policies (15 tables)',
      'Dropped all anon UPDATE policies except system_alerts (10 tables)',
      'Replaced system_alerts UPDATE with restrictive mark-as-read policy (USING is_read=false, WITH CHECK is_read=true)',
      'Dropped all anon INSERT policies except watchlist (23 tables)',
      'Dropped all service_role policies (19 tables) as dead code',
      'Created security_audit_log table with RLS enabled'
    ),
    'remaining_anon_access', jsonb_build_object(
      'select', 'All tables with existing SELECT policies (read-only dashboard access)',
      'insert', 'watchlist only (frontend adds assets)',
      'update', 'system_alerts only (mark as read, restricted to is_read=false -> is_read=true)',
      'delete', 'none'
    )
  ),
  'phase3_migration'
);

-- ============================================================
-- PART 7: Revoke EXECUTE on SECURITY DEFINER functions from anon/authenticated
-- These functions bypass RLS and were callable via the public REST API
-- Backend (service_role) retains access as the function owner
-- ============================================================

REVOKE EXECUTE ON FUNCTION public.deduct_portfolio_balance_locked(uuid, numeric) FROM anon, authenticated;
-- F11-1: the following four functions were never created by any migration in
-- this repository (they exist out-of-band in the dev database only). A bare
-- REVOKE on a missing function aborts a fresh sequential replay, so guard each
-- with to_regprocedure — exactly matching the pattern in
-- 20260706000001_deep_audit_p0_guardrails.sql and
-- 20260828000001_session11_schema_integrity.sql.
DO $$
DECLARE
    fn regprocedure;
BEGIN
    FOREACH fn IN ARRAY ARRAY[
        to_regprocedure('public.modify_trade_with_audit(uuid,integer,numeric,numeric,text,jsonb,jsonb,text)'),
        to_regprocedure('public.rls_auto_enable()'),
        to_regprocedure('public.run_daily_cleanup()'),
        to_regprocedure('public.run_daily_portfolio_reset()')
    ]
    LOOP
        IF fn IS NOT NULL THEN
            EXECUTE format('REVOKE EXECUTE ON FUNCTION %s FROM anon, authenticated', fn);
        END IF;
    END LOOP;
END $$;
