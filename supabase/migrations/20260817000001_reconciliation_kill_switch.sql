-- Migration: Persist live-trading kill switch
-- Motivation (CODE_REVIEW_FINDINGS 6.1): the reconciliation kill-switch was
-- memory-only, so a broker-agent restart silently re-armed live trading.
-- This key/value table lets the broker agent persist the flag across restarts.
--
-- Access: only via the service-role key (RLS enabled, no policies -> anon and
-- authenticated roles get nothing), matching the lockdown pattern of
-- 20260630000002_lockdown_rls_policies.sql.

CREATE TABLE IF NOT EXISTS public.runtime_config (
    key TEXT PRIMARY KEY,
    value JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE public.runtime_config ENABLE ROW LEVEL SECURITY;

-- No policies: RLS is on with zero policies, so only the service_role key
-- (which bypasses RLS) can read or write this table.
--
-- Going live: the broker agent reads this flag at startup and always applies
-- it (fail-closed default). To enable live trading after a reconciliation
-- pass, set it explicitly via the service-role key:
--   INSERT INTO public.runtime_config (key, value)
--   VALUES ('live_trading_enabled', 'true')
--   ON CONFLICT (key) DO UPDATE SET value = 'true', updated_at = now();
