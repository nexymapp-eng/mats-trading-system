-- Migration: R1 live-schema repair (F20-1 — drifted live Supabase database)
-- Date: 2026-08-31
--
-- Context (IBKR_PAPER_VALIDATION_REPORT.md, Session 20): the LIVE Supabase
-- project is behind the migration history. It is missing:
--   - the `runtime_config` table      (canonical: 20260817000001)
--   - the `broker_execution_log` table (canonical: 20260629000001)
--   - trades columns added after its creation (canonical: 20260421000001,
--     20260712000001, 20260727000001) — this is what made live reconciliation
--     fail, and what the `trades.side does not exist` confusion traced back to
--     (canonical column is `direction`; there is no trades.side anywhere).
--   - the `trade_partial_closes` table (canonical: 20260727000001)
--   - portfolio pause columns          (canonical: 20260727000001)
--
-- This migration is a TARGETED REPAIR: it re-asserts those canonical objects
-- idempotently (IF NOT EXISTS / guarded DO blocks), so it can be applied to
-- the drifted live database via the Supabase SQL Editor WITHOUT a full fresh
-- replay. On a fresh database every statement here is a no-op because the
-- canonical migrations already created the objects — the two histories
-- converge to the same schema.
--
-- It deliberately does NOT duplicate RPC/trigger migrations (session 16 SL/TP
-- defenses, atomic RPCs, RLS lockdowns): those require the full fresh replay
-- covered by AUD-19-P0-1 and cannot be safely "summarized".

-- ============================================================
-- 1. runtime_config (canonical: 20260817000001)
-- ============================================================
CREATE TABLE IF NOT EXISTS public.runtime_config (
    key TEXT PRIMARY KEY,
    value JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE public.runtime_config ENABLE ROW LEVEL SECURITY;

-- ============================================================
-- 2. broker_execution_log (canonical: 20260629000001)
-- ============================================================
CREATE TABLE IF NOT EXISTS public.broker_execution_log (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    event_type TEXT NOT NULL,
    request_payload JSONB,
    response_payload JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_broker_exec_log_event
    ON public.broker_execution_log (event_type, created_at DESC);

ALTER TABLE public.broker_execution_log ENABLE ROW LEVEL SECURITY;

-- ============================================================
-- 3. trades columns (canonical: 20260421000001 / 20260712000001 / 20260727000001)
--    Copied verbatim (column name + type + default) from the canonical files.
-- ============================================================
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1;
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS close_reason TEXT;
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS is_manual BOOLEAN DEFAULT false;
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS operator_rationale TEXT;
ALTER TABLE public.trades ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ DEFAULT now() NOT NULL;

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

-- ============================================================
-- 4. portfolio pause columns (canonical: 20260727000001)
-- ============================================================
ALTER TABLE public.portfolio ADD COLUMN IF NOT EXISTS is_trading_paused BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE public.portfolio ADD COLUMN IF NOT EXISTS pause_reason TEXT;
ALTER TABLE public.portfolio ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1;

-- ============================================================
-- 5. trade_partial_closes (canonical: 20260727000001, including its
--    tp1/tp2 idempotency unique index)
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

ALTER TABLE public.trade_partial_closes
    ADD COLUMN IF NOT EXISTS closed_at TIMESTAMPTZ NOT NULL DEFAULT now();
ALTER TABLE public.trade_partial_closes
    ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT now();

ALTER TABLE public.trade_partial_closes ENABLE ROW LEVEL SECURITY;

DO $$ BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_policies
    WHERE policyname = 'anon_select_trade_partial_closes'
      AND tablename = 'trade_partial_closes'
  ) THEN
    CREATE POLICY anon_select_trade_partial_closes
      ON public.trade_partial_closes FOR SELECT TO anon USING (true);
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_partial_closes_trade_id
    ON public.trade_partial_closes (trade_id);

CREATE UNIQUE INDEX IF NOT EXISTS uq_partial_closes_tp_event
    ON public.trade_partial_closes (trade_id, close_type)
    WHERE close_type IN ('tp1', 'tp2');