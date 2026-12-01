-- Migration: Add idempotency_key to trades + SELECT FOR UPDATE RPC for portfolio
-- Feature: Phase 2 — Code Reliability
-- Purpose: Prevent duplicate trade insertion (idempotency) and restore row-level
--          locking (SELECT FOR UPDATE) on the portfolio balance deduction path.

-- ───────────────────────────────────────────────────────────────────────────
-- 1. Idempotency key on trades
-- ───────────────────────────────────────────────────────────────────────────
-- Allows the workflow to detect and prevent duplicate trade insertion when a
-- scan cycle is retried or two concurrent workflows race for the same symbol.
-- Partial unique index: NULLs are allowed (backward-compatible for existing rows).

ALTER TABLE trades ADD COLUMN IF NOT EXISTS idempotency_key TEXT;

CREATE UNIQUE INDEX IF NOT EXISTS idx_trades_idempotency_key
    ON trades (idempotency_key)
    WHERE idempotency_key IS NOT NULL;

-- ───────────────────────────────────────────────────────────────────────────
-- 2. RPC: deduct_portfolio_balance_locked (SELECT FOR UPDATE)
-- ───────────────────────────────────────────────────────────────────────────
-- Atomically reads the current_balance WITH a row lock, deducts the deployed
-- capital, and updates the row — all inside a single transaction. This closes
-- the TOCTOU gap that existed between the separate SELECT and optimistic UPDATE.
--
-- Returns:
--   new_balance  — the updated balance after deduction
--   success      — TRUE if the deduction was applied
--   error_msg    — NULL on success, human-readable reason on failure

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
    v_version INTEGER;
    v_updated_balance NUMERIC;
BEGIN
    -- SELECT FOR UPDATE locks the portfolio row for the duration of this
    -- transaction, preventing concurrent trades from reading a stale balance.
    SELECT current_balance, version
      INTO v_current_balance, v_version
    FROM portfolio
    WHERE id = p_portfolio_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RETURN QUERY SELECT 0::NUMERIC, FALSE, 'Portfolio not found'::TEXT;
        RETURN;
    END IF;

    IF p_amount IS NULL OR p_amount < 0 THEN
        RETURN QUERY SELECT v_current_balance, FALSE, 'Invalid deduction amount'::TEXT;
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

-- Grant execute to anon (service_role bypasses RLS, but explicit grant is clearer)
GRANT EXECUTE ON FUNCTION deduct_portfolio_balance_locked(UUID, NUMERIC) TO anon, authenticated;
