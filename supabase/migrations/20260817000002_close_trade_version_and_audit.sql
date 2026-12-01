-- Migration: close_trade_atomic version bump + SECURITY DEFINER grant audit
--
-- 1) Optimistic-lock fix (CODE_REVIEW_FINDINGS 7.1):
--    close_trade_atomic updated trades WITHOUT incrementing trades.version
--    (only portfolio.version was bumped). Optimistic updates built by
--    shared/optimistic_lock.py rely on `WHERE version = expected`; a stale
--    monitor read could therefore match version N and overwrite a trade that
--    an atomic RPC had already changed. Both update branches (final and
--    partial) now increment version.
--
-- 2) Grant audit (CODE_REVIEW_FINDINGS 7.2):
--    The deep-audit migrations revoked EXECUTE on SECURITY DEFINER functions
--    from anon/authenticated. This adds a queryable RPC so shared/tests/
--    test_migrations.py can assert automatically that no SECURITY DEFINER
--    function is executable by public API roles (guards against a future
--    migration re-granting anon).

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
               version             = v_trade.version + 1,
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
               tp1_hit            = CASE WHEN p_close_type = 'tp1' THEN TRUE ELSE tp1_hit END,
               tp1_hit_at         = CASE WHEN p_close_type = 'tp1' THEN now() ELSE tp1_hit_at END,
               tp2_hit            = CASE WHEN p_close_type = 'tp2' THEN TRUE ELSE tp2_hit END,
               tp2_hit_at         = CASE WHEN p_close_type = 'tp2' THEN now() ELSE tp2_hit_at END,
               version            = v_trade.version + 1,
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

REVOKE EXECUTE ON FUNCTION public.close_trade_atomic(
    UUID, TEXT, NUMERIC, NUMERIC, NUMERIC, TEXT, BOOLEAN,
    NUMERIC, NUMERIC, TEXT, BOOLEAN, UUID
) FROM anon, authenticated, public;
GRANT EXECUTE ON FUNCTION public.close_trade_atomic(
    UUID, TEXT, NUMERIC, NUMERIC, NUMERIC, TEXT, BOOLEAN,
    NUMERIC, NUMERIC, TEXT, BOOLEAN, UUID
) TO service_role;

-- ───────────────────────────────────────────────────────────────────────────
-- 2. SECURITY DEFINER grant audit (7.2)
-- ───────────────────────────────────────────────────────────────────────────
-- Lists every public SECURITY DEFINER function that anon or authenticated can
-- EXECUTE. The integration test shared/tests/test_migrations.py asserts the
-- result is empty so a future migration cannot silently re-grant anon.
CREATE OR REPLACE FUNCTION security_definer_public_grants()
RETURNS TABLE (function_name TEXT, granted_to TEXT)
LANGUAGE sql
STABLE
AS $$
    SELECT p.proname::text AS function_name,
           r.rolname::text AS granted_to
    FROM pg_proc p
    JOIN pg_namespace n ON n.oid = p.pronamespace
    CROSS JOIN pg_roles r
    WHERE p.prosecdef
      AND n.nspname = 'public'
      AND r.rolname IN ('anon', 'authenticated')
      AND has_function_privilege(r.rolname, p.oid, 'EXECUTE')
    ORDER BY p.proname, r.rolname;
$$;

REVOKE ALL ON FUNCTION public.security_definer_public_grants() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.security_definer_public_grants() TO service_role;
