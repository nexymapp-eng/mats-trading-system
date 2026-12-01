-- Migration: Deep audit news dedupe and portfolio reconciliation helpers

-- Deduplicate news using concrete columns so PostgREST upsert can target them
-- with on_conflict. Expression indexes cannot be referenced by supabase-py.
ALTER TABLE public.news_items
    ADD COLUMN IF NOT EXISTS normalized_url TEXT,
    ADD COLUMN IF NOT EXISTS dedupe_key TEXT;

CREATE OR REPLACE FUNCTION public.set_news_items_dedupe_fields()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
    NEW.normalized_url := NULLIF(lower(btrim(NEW.url)), '');
    NEW.dedupe_key := COALESCE(
        NEW.normalized_url,
        lower(btrim(NEW.source)) || ':' || lower(btrim(NEW.title)) || ':' || COALESCE(NEW.published_at::text, '')
    );
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_set_news_items_dedupe_fields ON public.news_items;
CREATE TRIGGER trg_set_news_items_dedupe_fields
BEFORE INSERT OR UPDATE OF url, source, title, published_at ON public.news_items
FOR EACH ROW
EXECUTE FUNCTION public.set_news_items_dedupe_fields();

REVOKE EXECUTE ON FUNCTION public.set_news_items_dedupe_fields() FROM anon, authenticated, public;
GRANT EXECUTE ON FUNCTION public.set_news_items_dedupe_fields() TO service_role;

CREATE INDEX IF NOT EXISTS idx_news_items_dedupe_key
    ON public.news_items (dedupe_key)
    WHERE dedupe_key IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_news_items_normalized_url
    ON public.news_items (normalized_url)
    WHERE normalized_url IS NOT NULL;

-- R2 fresh-replay guard: trades.remaining_quantity is only added later by
-- 20260727000001_broker_readiness_p0 (SECTION 1). Referencing it here aborts a
-- sequential replay on an empty database, so this first version of the view
-- uses quantity; 20260727000001 re-creates the view with remaining_quantity
-- once the column exists. Final schema is identical on dev/prod.
-- Lightweight reconciliation view for operator checks.
CREATE OR REPLACE VIEW public.portfolio_reconciliation_status
WITH (security_invoker = true) AS
SELECT
    p.id AS portfolio_id,
    p.is_active,
    p.initial_capital,
    p.current_balance,
    COALESCE(open_positions.open_capital, 0)::numeric(18, 2) AS open_capital,
    COALESCE(closed_positions.realized_pnl, 0)::numeric(18, 2) AS realized_pnl,
    (
        p.current_balance
        + COALESCE(open_positions.open_capital, 0)
        - p.initial_capital
        - COALESCE(closed_positions.realized_pnl, 0)
    )::numeric(18, 2) AS reconciliation_diff,
    now() AS checked_at
FROM public.portfolio p
LEFT JOIN LATERAL (
    SELECT sum(quantity * entry_price) AS open_capital
    FROM public.trades t
    WHERE t.portfolio_id = p.id
      AND t.status = 'open'
) open_positions ON true
LEFT JOIN LATERAL (
    -- R2 fresh-replay guard: realized_pnl also arrives later (20260727000001);
    -- first version uses pnl. 20260727000001 re-creates the view with
    -- COALESCE(realized_pnl, pnl, 0).
    SELECT sum(pnl) AS realized_pnl
    FROM public.trades t
    WHERE t.portfolio_id = p.id
      AND t.status = 'closed'
) closed_positions ON true;

REVOKE ALL ON public.portfolio_reconciliation_status FROM anon, authenticated, public;
GRANT SELECT ON public.portfolio_reconciliation_status TO service_role;

NOTIFY pgrst, 'reload schema';

-- Verification:
-- select * from public.portfolio_reconciliation_status where is_active = true;
