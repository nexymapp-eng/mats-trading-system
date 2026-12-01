-- Migration: Broker-readiness P0 — schema drift reconciliation + money guards
-- Date: 2026-07-27
-- Purpose:
--   1. Reconcile schema drift: columns used by code/RPCs but never created
--      by any migration (trades ~30 columns, trade_partial_closes table,
--      portfolio.is_trading_paused / pause_reason).
--   2. Prevent negative balances and trade opens during trading halt at the
--      database layer (defense-in-depth below the Python checks).
--   3. Make tp1/tp2 partial closes idempotent and set their flags atomically
--      inside close_trade_atomic.

-- ============================================================
-- SECTION 1: Schema drift — trades columns
-- ============================================================

ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS asset_type TEXT;
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS original_quantity DECIMAL(18,8);
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS remaining_quantity DECIMAL(18,8);

ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS realized_pnl DECIMAL(18,8) DEFAULT 0;
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS tp1_price DECIMAL(18,8);
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS tp2_price DECIMAL(18,8);
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS tp1 DECIMAL(18,8);
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS tp2 DECIMAL(18,8);
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS tp3 DECIMAL(18,8);
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS tp1_hit BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS tp2_hit BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS tp1_hit_at TIMESTAMPTZ;
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS tp2_hit_at TIMESTAMPTZ;
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS tp1_closed_qty DECIMAL(18,8);
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS tp2_closed_qty DECIMAL(18,8);
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS partial_exits JSONB DEFAULT '[]'::jsonb;
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS trailing_sl_active BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS trailing_sl_value DECIMAL(18,8);
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS trailing_sl_highest_price DECIMAL(18,8);
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS trailing_stop_active BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS trailing_stop_price DECIMAL(18,8);
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS trailing_stop_updated_at TIMESTAMPTZ;
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS btc_trend_at_entry TEXT;
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS btc_ema9_at_entry DECIMAL(18,8);
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS btc_ema21_at_entry DECIMAL(18,8);
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS funding_rate_at_entry DECIMAL(18,8);
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS mtf_4h_direction TEXT;
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS mtf_4h_confidence DECIMAL(18,8);
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS mtf_1h_direction TEXT;
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS mtf_1h_confidence DECIMAL(18,8);
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS mtf_15m_direction TEXT;
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS mtf_15m_confidence DECIMAL(18,8);
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS mtf_alignment_score DECIMAL(18,8);
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS market_regime_at_entry TEXT;

-- portfolio: orchestrator reads/writes is_trading_paused and pause_reason
-- (agents/orchestrator/main.py + risk_manager.py + shared/models.py)
ALTER TABLE public.portfolio ADD COLUMN IF NOT EXISTS is_trading_paused BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE public.portfolio ADD COLUMN IF NOT EXISTS pause_reason TEXT;

-- R2 fresh-replay repair: 20260706000002 created portfolio_reconciliation_status
-- without remaining_quantity/realized_pnl (those columns did not exist yet in a
-- sequential replay). Now that the columns exist, re-create the view with the
-- partial-close-aware exposure and re-assert its grants (idempotent).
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
    SELECT sum(COALESCE(remaining_quantity, quantity) * entry_price) AS open_capital
    FROM public.trades t
    WHERE t.portfolio_id = p.id
      AND t.status = 'open'
) open_positions ON true
LEFT JOIN LATERAL (
    SELECT sum(COALESCE(realized_pnl, pnl, 0)) AS realized_pnl
    FROM public.trades t
    WHERE t.portfolio_id = p.id
      AND t.status = 'closed'
) closed_positions ON true;

REVOKE ALL ON public.portfolio_reconciliation_status FROM anon, authenticated, public;
GRANT SELECT ON public.portfolio_reconciliation_status TO service_role;

-- ============================================================
-- SECTION 2: trade_partial_closes table (used by RPC + Python,
--            but no migration ever created it)
-- ============================================================

CREATE TABLE IF NOT EXISTS public.trade_partial_closes (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    trade_id UUID NOT NULL REFERENCES public.trades(id) ON DELETE CASCADE,
    close_type TEXT NOT NULL,
    quantity DECIMAL(18,8) NOT NULL,
    close_price DECIMAL(18,8) NOT NULL,
    pnl DECIMAL(18,8) DEFAULT 0,
    pnl_pct DECIMAL(8,4) DEFAULT 0,
    notes TEXT,
    closed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- In case the table already exists (production) without these columns:
ALTER TABLE public.trade_partial_closes ADD COLUMN IF NOT EXISTS closed_at TIMESTAMPTZ NOT NULL DEFAULT now();
ALTER TABLE public.trade_partial_closes ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT now();

ALTER TABLE public.trade_partial_closes ENABLE ROW LEVEL SECURITY;

-- anon SELECT policy (F11-2): 20260629000002 guarded its policy creation
-- because this table did not exist yet during a fresh sequential replay.
-- Now that the table exists, re-assert the policy so the fresh-deploy schema
-- matches the dev database (frontend reads trade_partial_closes via anon).
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE policyname = 'anon_select_trade_partial_closes' AND tablename = 'trade_partial_closes') THEN
    CREATE POLICY anon_select_trade_partial_closes ON public.trade_partial_closes FOR SELECT TO anon USING (true);
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_partial_closes_trade_id
    ON public.trade_partial_closes (trade_id);

-- Idempotency backstop at the storage layer: each tp1/tp2 event may be
-- recorded at most once per trade. Requires the pre-check dedupe first.
CREATE UNIQUE INDEX IF NOT EXISTS uq_partial_closes_tp_event
    ON public.trade_partial_closes (trade_id, close_type)
    WHERE close_type IN ('tp1', 'tp2');

-- ============================================================
-- SECTION 3: Non-negative balance constraint
-- ============================================================
-- Pre-check (must have returned 0 rows):
--   SELECT id FROM public.portfolio WHERE current_balance < 0;
-- Wrapped in a guarded block because PostgreSQL has no
-- ADD CONSTRAINT IF NOT EXISTS: this keeps the migration re-runnable.

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'portfolio_current_balance_nonnegative'
    ) THEN
        ALTER TABLE public.portfolio
            ADD CONSTRAINT portfolio_current_balance_nonnegative
            CHECK (current_balance >= 0);
    END IF;
END $$;

-- ============================================================
-- SECTION 4: open_trade_atomic — halt + balance guards
-- ============================================================
-- Same signature and return shape as before; adds two rejections:
--   'Trading is halted'      when portfolio.is_trading_halted = true
--   'Insufficient balance'   when current_balance < p_capital

CREATE OR REPLACE FUNCTION open_trade_atomic(
    p_trade JSONB,
    p_capital NUMERIC
) RETURNS TABLE (trade_id UUID, new_balance NUMERIC, success BOOLEAN, is_duplicate BOOLEAN, error_msg TEXT)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    v_idempotency_key TEXT := p_trade->>'idempotency_key';
    v_portfolio_id UUID := (p_trade->>'portfolio_id')::uuid;
    v_existing_trade_id UUID;
    v_current_balance NUMERIC;
    v_is_halted BOOLEAN;
    v_version INTEGER;
    v_new_balance NUMERIC;
    v_inserted_id UUID;
BEGIN
    -- Idempotency: if a trade with this key already exists, return it without
    -- deducting balance again (the first call already did).
    IF v_idempotency_key IS NOT NULL THEN
        SELECT id INTO v_existing_trade_id
          FROM trades
         WHERE idempotency_key = v_idempotency_key
         LIMIT 1;
        IF v_existing_trade_id IS NOT NULL THEN
            RETURN QUERY
                SELECT v_existing_trade_id, NULL::NUMERIC, TRUE, TRUE, NULL::TEXT;
            RETURN;
        END IF;
    END IF;

    -- Lock the portfolio row for the duration of this transaction.
    SELECT current_balance, is_trading_halted, version
      INTO v_current_balance, v_is_halted, v_version
    FROM portfolio
    WHERE id = v_portfolio_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RETURN QUERY SELECT NULL::UUID, 0::NUMERIC, FALSE, FALSE, 'Portfolio not found'::TEXT;
        RETURN;
    END IF;

    -- Guard: trading halt is a hard DB-level block, not just a Python check.
    IF COALESCE(v_is_halted, FALSE) THEN
        RETURN QUERY SELECT NULL::UUID, v_current_balance, FALSE, FALSE, 'Trading is halted'::TEXT;
        RETURN;
    END IF;

    IF p_capital IS NULL OR p_capital < 0 THEN
        RETURN QUERY SELECT NULL::UUID, v_current_balance, FALSE, FALSE, 'Invalid capital amount'::TEXT;
        RETURN;
    END IF;

    -- Guard: never open an unfunded trade (negative balance prevention).
    IF v_current_balance < p_capital THEN
        RETURN QUERY SELECT NULL::UUID, v_current_balance, FALSE, FALSE, 'Insufficient balance'::TEXT;
        RETURN;
    END IF;

    -- Insert the trade row from the JSONB payload. Only the columns the app
    -- supplies are written; all others (id, opened_at, version, defaults) are
    -- left to the table defaults. COALESCE preserves NOT NULL defaults.
    BEGIN
        INSERT INTO trades (
            portfolio_id, asset_id, symbol, asset_type, direction, status,
            entry_price, quantity, original_quantity, remaining_quantity,
            realized_pnl, stop_loss, take_profit, tp1_price, tp2_price,
            tp1_hit, tp2_hit, trailing_sl_active, trailing_stop_active,
            technical_report_id, sentiment_report_id, shariah_check_id,
            decision_score, decision_rationale, risk_assessment_id,
            btc_trend_at_entry, btc_ema9_at_entry, btc_ema21_at_entry,
            funding_rate_at_entry, mtf_4h_direction, mtf_4h_confidence,
            mtf_1h_direction, mtf_1h_confidence, mtf_15m_direction,
            mtf_15m_confidence, mtf_alignment_score, tp1, tp2, tp3,
            market_regime_at_entry, idempotency_key, is_manual,
            operator_rationale
        )
        SELECT
            (p_trade->>'portfolio_id')::uuid,
            (p_trade->>'asset_id')::uuid,
            p_trade->>'symbol',
            COALESCE(p_trade->>'asset_type', 'crypto'),
            p_trade->>'direction',
            p_trade->>'status',
            (p_trade->>'entry_price')::numeric,
            (p_trade->>'quantity')::numeric,
            NULLIF(p_trade->>'original_quantity', '')::numeric,
            NULLIF(p_trade->>'remaining_quantity', '')::numeric,
            COALESCE(NULLIF(p_trade->>'realized_pnl', '')::numeric, 0),
            (p_trade->>'stop_loss')::numeric,
            NULLIF(p_trade->>'take_profit', '')::numeric,
            NULLIF(p_trade->>'tp1_price', '')::numeric,
            NULLIF(p_trade->>'tp2_price', '')::numeric,
            COALESCE((p_trade->>'tp1_hit')::boolean, false),
            COALESCE((p_trade->>'tp2_hit')::boolean, false),
            COALESCE((p_trade->>'trailing_sl_active')::boolean, false),
            COALESCE((p_trade->>'trailing_stop_active')::boolean, false),
            NULLIF(p_trade->>'technical_report_id', '')::uuid,
            NULLIF(p_trade->>'sentiment_report_id', '')::uuid,
            NULLIF(p_trade->>'shariah_check_id', '')::uuid,
            NULLIF(p_trade->>'decision_score', '')::numeric,
            NULLIF(p_trade->>'decision_rationale', ''),
            NULLIF(p_trade->>'risk_assessment_id', '')::uuid,
            NULLIF(p_trade->>'btc_trend_at_entry', ''),
            NULLIF(p_trade->>'btc_ema9_at_entry', '')::numeric,
            NULLIF(p_trade->>'btc_ema21_at_entry', '')::numeric,
            NULLIF(p_trade->>'funding_rate_at_entry', '')::numeric,
            NULLIF(p_trade->>'mtf_4h_direction', ''),
            NULLIF(p_trade->>'mtf_4h_confidence', '')::numeric,
            NULLIF(p_trade->>'mtf_1h_direction', ''),
            NULLIF(p_trade->>'mtf_1h_confidence', '')::numeric,
            NULLIF(p_trade->>'mtf_15m_direction', ''),
            NULLIF(p_trade->>'mtf_15m_confidence', '')::numeric,
            NULLIF(p_trade->>'mtf_alignment_score', '')::numeric,
            NULLIF(p_trade->>'tp1', '')::numeric,
            NULLIF(p_trade->>'tp2', '')::numeric,
            NULLIF(p_trade->>'tp3', '')::numeric,
            NULLIF(p_trade->>'market_regime_at_entry', ''),
            v_idempotency_key,
            COALESCE((p_trade->>'is_manual')::boolean, false),
            NULLIF(p_trade->>'operator_rationale', '')
        RETURNING id INTO v_inserted_id;
    EXCEPTION
        WHEN unique_violation THEN
            -- Concurrent idempotency race: another call inserted first.
            SELECT id INTO v_existing_trade_id
              FROM trades
             WHERE idempotency_key = v_idempotency_key
             LIMIT 1;
            RETURN QUERY
                SELECT v_existing_trade_id, NULL::NUMERIC, TRUE, TRUE,
                       'concurrent_duplicate'::TEXT;
            RETURN;
    END;

    -- Deduct the deployed capital from the portfolio balance.
    UPDATE portfolio
       SET current_balance = current_balance - p_capital,
           updated_at      = now(),
           version         = v_version + 1
     WHERE id = v_portfolio_id
    RETURNING current_balance INTO v_new_balance;

    RETURN QUERY
        SELECT v_inserted_id, v_new_balance, TRUE, FALSE, NULL::TEXT;
END;
$$;

-- ============================================================
-- SECTION 5: deduct_portfolio_balance_locked — same guards
-- ============================================================

CREATE OR REPLACE FUNCTION deduct_portfolio_balance_locked(
    p_portfolio_id UUID,
    p_amount NUMERIC
) RETURNS TABLE (new_balance NUMERIC, success BOOLEAN, error_msg TEXT)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    v_current_balance NUMERIC;
    v_is_halted BOOLEAN;
    v_version INTEGER;
    v_updated_balance NUMERIC;
BEGIN
    SELECT current_balance, is_trading_halted, version
      INTO v_current_balance, v_is_halted, v_version
    FROM portfolio
    WHERE id = p_portfolio_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RETURN QUERY SELECT 0::NUMERIC, FALSE, 'Portfolio not found'::TEXT;
        RETURN;
    END IF;

    IF COALESCE(v_is_halted, FALSE) THEN
        RETURN QUERY SELECT v_current_balance, FALSE, 'Trading is halted'::TEXT;
        RETURN;
    END IF;

    IF p_amount IS NULL OR p_amount < 0 THEN
        RETURN QUERY SELECT v_current_balance, FALSE, 'Invalid deduction amount'::TEXT;
        RETURN;
    END IF;

    IF v_current_balance < p_amount THEN
        RETURN QUERY SELECT v_current_balance, FALSE, 'Insufficient balance'::TEXT;
        RETURN;
    END IF;

    UPDATE portfolio
       SET current_balance = current_balance - p_amount,
           updated_at      = now(),
           version         = v_version + 1
     WHERE id = p_portfolio_id
    RETURNING current_balance INTO v_updated_balance;

    RETURN QUERY SELECT v_updated_balance, TRUE, NULL::TEXT;
END;
$$;

-- ============================================================
-- SECTION 6: close_trade_atomic — idempotent tp1/tp2 + atomic flags
-- ============================================================
-- Changes vs previous version:
--   a) A repeated tp1 (or tp2) close on a trade whose flag is already set is
--      a no-op success (is_duplicate = TRUE) — no double PnL, no double
--      capital return.
--   b) tp1_hit/tp1_hit_at/tp2_hit/tp2_hit_at are set atomically inside this
--      transaction, so a crash after the RPC can never leave the flag unset
--      and allow a duplicate close.

CREATE OR REPLACE FUNCTION close_trade_atomic(
    p_trade_id UUID,
    p_close_type TEXT,
    p_quantity NUMERIC,
    p_close_price NUMERIC,
    p_realized_pnl NUMERIC,
    p_close_reason TEXT,
    p_is_final BOOLEAN,
    p_total_pnl NUMERIC DEFAULT NULL,
    p_total_pnl_pct NUMERIC DEFAULT NULL,
    p_operator_rationale TEXT DEFAULT NULL,
    p_is_manual BOOLEAN DEFAULT FALSE,
    p_smart_exit_signal_id UUID DEFAULT NULL
) RETURNS TABLE (success BOOLEAN, new_balance NUMERIC, realized_pnl NUMERIC, is_duplicate BOOLEAN, status TEXT, error_msg TEXT)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    v_trade RECORD;
    v_portfolio_id UUID;
    v_current_balance NUMERIC;
    v_daily_pnl NUMERIC;
    v_total_pnl NUMERIC;
    v_version INTEGER;
    v_new_balance NUMERIC;
    v_capital_returned NUMERIC;
    v_new_remaining NUMERIC;
    v_new_realized NUMERIC;
    v_resulting_status TEXT;
BEGIN
    -- Lock the trade row.
    SELECT * INTO v_trade
      FROM trades
     WHERE id = p_trade_id
     FOR UPDATE;

    IF NOT FOUND THEN
        RETURN QUERY SELECT FALSE, 0::NUMERIC, 0::NUMERIC, FALSE, NULL::TEXT, 'Trade not found'::TEXT;
        RETURN;
    END IF;

    -- Idempotency: a final close on an already-closed trade is a no-op success.
    IF p_is_final AND v_trade.status = 'closed' THEN
        RETURN QUERY
            SELECT TRUE, NULL::NUMERIC, COALESCE(v_trade.realized_pnl, 0),
                   TRUE, 'closed'::TEXT, NULL::TEXT;
        RETURN;
    END IF;

    IF v_trade.status = 'closed' THEN
        RETURN QUERY SELECT FALSE, NULL::NUMERIC, 0::NUMERIC, FALSE, 'closed'::TEXT,
                     'Trade already closed'::TEXT;
        RETURN;
    END IF;

    -- Idempotency: repeated tp1/tp2 events are no-op successes.
    IF p_close_type = 'tp1' AND COALESCE(v_trade.tp1_hit, FALSE) THEN
        RETURN QUERY SELECT TRUE, NULL::NUMERIC, 0::NUMERIC, TRUE,
                     v_trade.status::TEXT, 'tp1 already recorded'::TEXT;
        RETURN;
    END IF;
    IF p_close_type = 'tp2' AND COALESCE(v_trade.tp2_hit, FALSE) THEN
        RETURN QUERY SELECT TRUE, NULL::NUMERIC, 0::NUMERIC, TRUE,
                     v_trade.status::TEXT, 'tp2 already recorded'::TEXT;
        RETURN;
    END IF;

    v_portfolio_id := v_trade.portfolio_id;

    -- Lock the portfolio row before touching the trade/audit tables. If the
    -- portfolio cannot be reconciled, the trade close must not be recorded.
    SELECT current_balance, daily_pnl, total_pnl, version
      INTO v_current_balance, v_daily_pnl, v_total_pnl, v_version
    FROM portfolio
    WHERE id = v_portfolio_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RETURN QUERY SELECT FALSE, NULL::NUMERIC, 0::NUMERIC, FALSE,
                     v_trade.status::TEXT, 'Portfolio not found for realization'::TEXT;
        RETURN;
    END IF;

    v_new_remaining := COALESCE(v_trade.remaining_quantity, v_trade.quantity) - p_quantity;

    IF p_quantity IS NULL OR p_quantity <= 0 THEN
        RETURN QUERY SELECT FALSE, v_current_balance, 0::NUMERIC, FALSE,
                     v_trade.status::TEXT, 'Invalid close quantity'::TEXT;
        RETURN;
    END IF;

    IF p_quantity > COALESCE(v_trade.remaining_quantity, v_trade.quantity) THEN
        RETURN QUERY SELECT FALSE, v_current_balance, 0::NUMERIC, FALSE,
                     v_trade.status::TEXT, 'Close quantity exceeds remaining quantity'::TEXT;
        RETURN;
    END IF;

    -- Audit row: always record the close slice only after both trade and
    -- portfolio rows are locked and validated.
    INSERT INTO trade_partial_closes (
        trade_id, close_type, quantity, close_price, pnl, pnl_pct, notes
    ) VALUES (
        p_trade_id, p_close_type, p_quantity, p_close_price, p_realized_pnl,
        CASE WHEN (v_trade.entry_price * p_quantity) > 0
             THEN (p_realized_pnl / (v_trade.entry_price * p_quantity)) * 100
             ELSE 0 END,
        p_operator_rationale
    );

    v_capital_returned := (v_trade.entry_price * p_quantity) + p_realized_pnl;

    IF p_is_final THEN
        v_resulting_status := 'closed';
        UPDATE trades
           SET status              = 'closed',
               exit_price          = p_close_price,
               pnl                 = COALESCE(p_total_pnl, p_realized_pnl),
               pnl_pct             = COALESCE(p_total_pnl_pct, 0),
               closed_at           = now(),
               close_reason        = p_close_reason,
               remaining_quantity  = 0,
               realized_pnl        = COALESCE(v_trade.realized_pnl, 0) + p_realized_pnl,
               is_manual           = p_is_manual,
               operator_rationale  = p_operator_rationale,
               smart_exit_triggered = (p_close_reason = 'smart_exit'),
               smart_exit_signal_id = p_smart_exit_signal_id,
               updated_at          = now()
         WHERE id = p_trade_id;
    ELSE
        v_new_realized := COALESCE(v_trade.realized_pnl, 0) + p_realized_pnl;
        v_resulting_status := CASE WHEN v_new_remaining <= 0 THEN 'closed' ELSE v_trade.status END;

        UPDATE trades
           SET remaining_quantity = GREATEST(v_new_remaining, 0),
               realized_pnl       = v_new_realized,
               is_manual          = p_is_manual,
               operator_rationale = p_operator_rationale,
               status             = v_resulting_status,
               closed_at          = CASE WHEN v_resulting_status = 'closed' THEN now() ELSE closed_at END,
               exit_price         = CASE WHEN v_resulting_status = 'closed' THEN p_close_price ELSE exit_price END,
               -- tp flags are set atomically with the close slice itself:
               tp1_hit            = CASE WHEN p_close_type = 'tp1' THEN TRUE ELSE tp1_hit END,
               tp1_hit_at         = CASE WHEN p_close_type = 'tp1' THEN now() ELSE tp1_hit_at END,
               tp2_hit            = CASE WHEN p_close_type = 'tp2' THEN TRUE ELSE tp2_hit END,
               tp2_hit_at         = CASE WHEN p_close_type = 'tp2' THEN now() ELSE tp2_hit_at END,
               updated_at         = now()
         WHERE id = p_trade_id;
    END IF;

    UPDATE portfolio
       SET current_balance = current_balance + v_capital_returned,
           daily_pnl       = COALESCE(daily_pnl, 0) + p_realized_pnl,
           total_pnl       = COALESCE(total_pnl, 0) + p_realized_pnl,
           updated_at      = now(),
           version         = v_version + 1
     WHERE id = v_portfolio_id
    RETURNING current_balance INTO v_new_balance;

    RETURN QUERY
        SELECT TRUE, v_new_balance, p_realized_pnl, FALSE, v_resulting_status, NULL::TEXT;
END;
$$;

-- ============================================================
-- SECTION 7: Re-apply privilege lockdown (defensive — CREATE OR
-- REPLACE preserves grants, but restate them explicitly)
-- ============================================================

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

REVOKE EXECUTE ON FUNCTION public.deduct_portfolio_balance_locked(UUID, NUMERIC) FROM anon, authenticated, public;
GRANT EXECUTE ON FUNCTION public.deduct_portfolio_balance_locked(UUID, NUMERIC) TO service_role;

NOTIFY pgrst, 'reload schema';
