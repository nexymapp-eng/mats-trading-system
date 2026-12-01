-- Migration: R1 broker order lifecycle — persistent broker order state (AUD-19-P1-1 / F01-1 / F01-2)
-- Date: 2026-08-31
--
-- Purpose:
--   1. Persistent, auditable broker order state (`broker_orders`) so an order's
--      intent is durably recorded BEFORE any network submission (write-ahead),
--      and an UNKNOWN outcome is never lost across restarts.
--   2. Exactly-once support: `client_order_id` is UNIQUE — a retried request
--      carrying the same client_order_id can never create a second order row,
--      and the execution adapter refuses to re-submit for an existing row.
--   3. UNKNOWN resolution is constrained: UNKNOWN ≠ FILLED ≠ REJECTED. A
--      transition out of SUBMIT_UNKNOWN into any confirmed state REQUIRES a
--      broker_order_id as evidence (enforced by trigger), so reconciliation
--      can never guess a state.
--   4. Money columns are NUMERIC(18,8) — never float — matching the trades
--      canonical precision.
--
-- Canonical schema decision (RELEASE R1): this table IS the canonical
-- broker-order lifecycle schema. Code (agents/broker_execution/order_store.py)
-- and tests must stay aligned with this DDL.
--
-- Replayability: every statement is idempotent (IF NOT EXISTS / guarded DO
-- blocks). Safe on both fresh databases and the drifted live database.
--
-- Access: RLS enabled with NO policies — only the service-role key (which
-- bypasses RLS) may read or write, matching the runtime_config lockdown
-- pattern of 20260817000001_reconciliation_kill_switch.sql.

CREATE TABLE IF NOT EXISTS public.broker_orders (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    client_order_id TEXT NOT NULL,
    broker_name TEXT NOT NULL DEFAULT 'IBKR',
    broker_order_id TEXT,
    trade_id UUID REFERENCES public.trades(id) ON DELETE RESTRICT,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
    order_type TEXT NOT NULL DEFAULT 'market' CHECK (order_type IN ('market', 'limit')),
    intent TEXT NOT NULL DEFAULT 'entry' CHECK (intent IN ('entry', 'exit_partial', 'exit_full', 'unwind')),
    internal_status TEXT NOT NULL CHECK (internal_status IN (
        'PENDING_SUBMIT', 'SUBMITTED', 'PARTIALLY_FILLED', 'FILLED', 'CANCELED',
        'REJECTED', 'EXPIRED', 'SUBMIT_UNKNOWN', 'SUBMIT_FAILED')),
    broker_status TEXT,
    requested_qty DECIMAL(18,8) CHECK (requested_qty IS NULL OR requested_qty > 0),
    requested_notional DECIMAL(18,8) CHECK (requested_notional IS NULL OR requested_notional > 0),
    requested_price DECIMAL(18,8) CHECK (requested_price IS NULL OR requested_price > 0),
    filled_qty DECIMAL(18,8) NOT NULL DEFAULT 0,
    remaining_qty DECIMAL(18,8) CHECK (remaining_qty IS NULL OR remaining_qty >= 0),
    avg_fill_price DECIMAL(18,8) CHECK (avg_fill_price IS NULL OR avg_fill_price > 0),
    error_code TEXT,
    error_message TEXT,
    reconciliation_count INTEGER NOT NULL DEFAULT 0 CHECK (reconciliation_count >= 0),
    last_reconciled_at TIMESTAMPTZ,
    reconciliation_note TEXT,
    submitted_at TIMESTAMPTZ,
    filled_at TIMESTAMPTZ,
    cancelled_at TIMESTAMPTZ,
    raw_request JSONB,
    raw_response JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    version INTEGER NOT NULL DEFAULT 1,

    -- Exactly-once identity: one client_order_id ever.
    CONSTRAINT broker_orders_client_order_id_unique UNIQUE (client_order_id),
    -- An order must carry a quantity OR a notional (cashQty) intent.
    CONSTRAINT broker_orders_has_request CHECK (requested_qty IS NOT NULL OR requested_notional IS NOT NULL),
    CONSTRAINT broker_orders_filled_qty_nonnegative CHECK (filled_qty >= 0),
    -- Filled can never exceed what was requested.
    CONSTRAINT broker_orders_filled_le_requested CHECK (requested_qty IS NULL OR filled_qty <= requested_qty),
    CONSTRAINT broker_orders_avg_fill_price_positive CHECK (avg_fill_price IS NULL OR avg_fill_price > 0),
    -- HTTP 200 is not proof of acceptance (defect B2): a row claiming an
    -- accepted/working state must carry a real broker order id.
    CONSTRAINT broker_orders_submitted_has_broker_id CHECK (
        internal_status NOT IN ('SUBMITTED', 'PARTIALLY_FILLED', 'FILLED')
        OR broker_order_id IS NOT NULL)
);

-- One broker_order_id may map to at most one local order per broker.
CREATE UNIQUE INDEX IF NOT EXISTS uq_broker_orders_broker_order_id
    ON public.broker_orders (broker_name, broker_order_id)
    WHERE broker_order_id IS NOT NULL;

-- Reconciliation scans only unresolved rows.
CREATE INDEX IF NOT EXISTS idx_broker_orders_open
    ON public.broker_orders (internal_status, created_at)
    WHERE internal_status IN ('PENDING_SUBMIT', 'SUBMITTED', 'PARTIALLY_FILLED', 'SUBMIT_UNKNOWN', 'SUBMIT_FAILED');

CREATE INDEX IF NOT EXISTS idx_broker_orders_symbol ON public.broker_orders (symbol);
CREATE INDEX IF NOT EXISTS idx_broker_orders_trade_id ON public.broker_orders (trade_id);

ALTER TABLE public.broker_orders ENABLE ROW LEVEL SECURITY;

-- No policies: only service_role (RLS bypass) can access this table.

-- ============================================================
-- Lifecycle guard trigger (design rule: terminal = immutable)
-- ============================================================
-- Enforced by the database, not by developer discipline:
--   1. Rows in a terminal state (FILLED/CANCELED/REJECTED/EXPIRED) can never
--      be updated again.
--   2. filled_qty is monotonically non-decreasing.
--   3. Resolving SUBMIT_UNKNOWN (or an untracked PENDING_SUBMIT) into a
--      confirmed state requires broker_order_id evidence — no guessing.

CREATE OR REPLACE FUNCTION public.trg_fn_broker_orders_lifecycle_guard()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF OLD.internal_status IN ('FILLED', 'CANCELED', 'REJECTED', 'EXPIRED') THEN
        RAISE EXCEPTION 'broker_orders % is terminal (%) — no further transitions allowed',
            OLD.client_order_id, OLD.internal_status;
    END IF;

    IF NEW.filled_qty < OLD.filled_qty THEN
        RAISE EXCEPTION 'broker_orders % filled_qty decreased (% -> %) — corrupt broker data rejected',
            OLD.client_order_id, OLD.filled_qty, NEW.filled_qty;
    END IF;

    IF OLD.internal_status IN ('SUBMIT_UNKNOWN', 'PENDING_SUBMIT')
       AND NEW.internal_status IN ('SUBMITTED', 'PARTIALLY_FILLED', 'FILLED', 'CANCELED', 'REJECTED', 'EXPIRED')
       AND NEW.broker_order_id IS NULL THEN
        RAISE EXCEPTION 'broker_orders % cannot be resolved from % without broker_order_id evidence',
            OLD.client_order_id, OLD.internal_status;
    END IF;

    NEW.updated_at := now();
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_broker_orders_lifecycle_guard ON public.broker_orders;

CREATE TRIGGER trg_broker_orders_lifecycle_guard
    BEFORE UPDATE ON public.broker_orders
    FOR EACH ROW
    EXECUTE FUNCTION public.trg_fn_broker_orders_lifecycle_guard();

COMMENT ON TABLE public.broker_orders IS
    'Persistent broker order lifecycle (AUD-19-P1-1). Intent is written BEFORE network submission; SUBMIT_UNKNOWN is resolved exclusively by reconciliation using broker_order_id evidence; terminal states are immutable (trigger-enforced). service_role only (RLS, no policies).';