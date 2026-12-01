-- Migration: Deep audit P0 guardrails
-- Purpose: lock down sensitive SECURITY DEFINER RPCs and make portfolio
--          selection deterministic with exactly one active portfolio.

-- 1. Deterministic active/default portfolio marker.
ALTER TABLE public.portfolio
    ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT false;

-- Pick the portfolio that owns open trades; otherwise keep the oldest row.
WITH selected AS (
    SELECT p.id
    FROM public.portfolio p
    LEFT JOIN public.trades t
      ON t.portfolio_id = p.id
     AND t.status = 'open'
    GROUP BY p.id, p.created_at
    ORDER BY count(t.id) DESC, p.created_at ASC
    LIMIT 1
)
UPDATE public.portfolio p
   SET is_active = (p.id = (SELECT id FROM selected)),
       updated_at = now();

CREATE UNIQUE INDEX IF NOT EXISTS one_active_portfolio
    ON public.portfolio (is_active)
    WHERE is_active = true;

-- 2. Sensitive SECURITY DEFINER functions must not be executable via public API roles.
REVOKE EXECUTE ON FUNCTION public.open_trade_atomic(JSONB, NUMERIC) FROM anon, authenticated, public;
GRANT EXECUTE ON FUNCTION public.open_trade_atomic(JSONB, NUMERIC) TO service_role;

REVOKE EXECUTE ON FUNCTION public.close_trade_atomic(
    UUID, TEXT, NUMERIC, NUMERIC, NUMERIC, TEXT, BOOLEAN,
    NUMERIC, NUMERIC, TEXT, BOOLEAN, UUID
) FROM anon, authenticated, public;
GRANT EXECUTE ON FUNCTION public.close_trade_atomic(
    UUID, TEXT, NUMERIC, NUMERIC, NUMERIC, TEXT, BOOLEAN,
    NUMERIC, NUMERIC, TEXT, BOOLEAN, UUID
) TO service_role;

DO $$
DECLARE
    fn regprocedure;
BEGIN
    FOREACH fn IN ARRAY ARRAY[
        to_regprocedure('public.deduct_portfolio_balance_locked(uuid,numeric)'),
        to_regprocedure('public.modify_trade_with_audit(uuid,integer,numeric,numeric,text,jsonb,jsonb,text)'),
        to_regprocedure('public.rls_auto_enable()'),
        to_regprocedure('public.run_daily_cleanup()'),
        to_regprocedure('public.run_daily_portfolio_reset()')
    ]
    LOOP
        IF fn IS NOT NULL THEN
            EXECUTE format('REVOKE EXECUTE ON FUNCTION %s FROM anon, authenticated, public', fn);
            EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO service_role', fn);
            EXECUTE format('ALTER FUNCTION %s SET search_path = public', fn);
        END IF;
    END LOOP;
END $$;

ALTER FUNCTION public.open_trade_atomic(JSONB, NUMERIC) SET search_path = public;
ALTER FUNCTION public.close_trade_atomic(
    UUID, TEXT, NUMERIC, NUMERIC, NUMERIC, TEXT, BOOLEAN,
    NUMERIC, NUMERIC, TEXT, BOOLEAN, UUID
) SET search_path = public;
DO $$
BEGIN
    -- F11-1: `rls_auto_enable()` is an out-of-band function (never created by
    -- any in-repo migration). Guard the ALTER so a fresh replay does not break.
    IF to_regprocedure('public.rls_auto_enable()') IS NOT NULL THEN
        ALTER FUNCTION public.rls_auto_enable() SET search_path = pg_catalog;
    END IF;
END $$;

NOTIFY pgrst, 'reload schema';

-- Verification:
-- select count(*) from public.portfolio where is_active = true;
-- select t.id, t.symbol, t.portfolio_id from public.trades t
-- where t.status = 'open' and t.portfolio_id <> (select id from public.portfolio where is_active = true);
