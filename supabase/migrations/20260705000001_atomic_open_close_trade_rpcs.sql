-- Migration: Atomic open/close trade RPCs (P2 — Accounting & Atomicity)
-- Purpose: Eliminate the gap between trade insert/update and portfolio balance
--          accounting. Both open and close now execute inside a single
--          Postgres transaction so a trade can never exist without a matching
--          portfolio impact.
--
-- Constitution Principle IV: Fail Safe — these RPCs are all-or-nothing.

-- ───────────────────────────────────────────────────────────────────────────
-- 1. RPC: open_trade_atomic
-- ───────────────────────────────────────────────────────────────────────────
-- Inserts a trade row AND deducts the deployed capital from portfolio
-- current_balance in one transaction. Idempotent on idempotency_key.
--
-- Params:
--   p_trade   — JSONB of the trade row (same shape the app used to insert)
--   p_capital — NUMERIC capital to deduct (entry_price * quantity)
--
-- Returns:
--   trade_id     UUID  — the inserted (or existing) trade id
--   new_balance  NUMERIC — portfolio balance after deduction
--   success      BOOLEAN
--   is_duplicate BOOLEAN — TRUE if an existing idempotency_key was reused
--   error_msg    TEXT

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
    SELECT current_balance, version
      INTO v_current_balance, v_version
    FROM portfolio
    WHERE id = v_portfolio_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RETURN QUERY SELECT NULL::UUID, 0::NUMERIC, FALSE, FALSE, 'Portfolio not found'::TEXT;
        RETURN;
    END IF;

    IF p_capital IS NULL OR p_capital < 0 THEN
        RETURN QUERY SELECT NULL::UUID, v_current_balance, FALSE, FALSE, 'Invalid capital amount'::TEXT;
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

GRANT EXECUTE ON FUNCTION open_trade_atomic(JSONB, NUMERIC) TO anon, authenticated;


-- ───────────────────────────────────────────────────────────────────────────
-- 2. RPC: close_trade_atomic
-- ───────────────────────────────────────────────────────────────────────────
-- Records a partial or final close, updates the trade row, and returns the
-- realized capital + PnL to the portfolio — all in one transaction. Idempotent
-- for final closes (a second final close on an already-closed trade is a
-- no-op success).
--
-- Params:
--   p_trade_id            UUID
--   p_close_type          TEXT  (tp1/tp2/full_tp/trailing/stop_loss/smart_exit/manual)
--   p_quantity            NUMERIC — quantity being closed in this slice
--   p_close_price         NUMERIC
--   p_realized_pnl        NUMERIC — PnL for this slice only
--   p_close_reason        TEXT
--   p_is_final            BOOLEAN — TRUE = full close (status -> closed)
--   p_total_pnl           NUMERIC — total realized PnL to store on the trade (final only)
--   p_total_pnl_pct       NUMERIC — total PnL % (final only)
--   p_operator_rationale  TEXT (optional)
--   p_is_manual           BOOLEAN (optional, default false)
--   p_smart_exit_signal_id UUID (optional)
--
-- Returns:
--   success      BOOLEAN
--   new_balance  NUMERIC — portfolio balance after capital return
--   realized_pnl NUMERIC — PnL booked for this slice
--   is_duplicate BOOLEAN — TRUE if final close was a no-op on a closed trade
--   status       TEXT    — resulting trade status
--   error_msg    TEXT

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

GRANT EXECUTE ON FUNCTION close_trade_atomic(
    UUID, TEXT, NUMERIC, NUMERIC, NUMERIC, TEXT, BOOLEAN,
    NUMERIC, NUMERIC, TEXT, BOOLEAN, UUID
) TO anon, authenticated;
