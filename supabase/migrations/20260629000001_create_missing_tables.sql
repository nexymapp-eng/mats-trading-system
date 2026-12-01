-- Migration: Create 8 missing tables referenced by the codebase.
-- Must run BEFORE 20260630000002_lockdown_rls_policies.sql which creates
-- policies on some of these tables.

-- 1. api_keys — DB-backed API key authentication (shared/auth.py)
CREATE TABLE IF NOT EXISTS api_keys (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    key_hash TEXT NOT NULL,
    name TEXT,
    is_active BOOLEAN NOT NULL DEFAULT true,
    expires_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_api_keys_hash_active
    ON api_keys (key_hash) WHERE is_active = true;

ALTER TABLE api_keys ENABLE ROW LEVEL SECURITY;

-- 2. pending_entries — Confirmation candle pending trades (entry_confirmation.py)
CREATE TABLE IF NOT EXISTS pending_entries (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    symbol TEXT NOT NULL,
    asset_type TEXT NOT NULL DEFAULT 'crypto',
    direction TEXT NOT NULL,
    confirmation_type TEXT NOT NULL DEFAULT 'candle_close',
    tech_report_id UUID,
    sentiment_report_id UUID,
    combined_score NUMERIC,
    effective_threshold NUMERIC,
    decision_rationale TEXT,
    trigger_reason TEXT,
    entry_price NUMERIC,
    expires_at TIMESTAMPTZ NOT NULL,
    confirmed BOOLEAN NOT NULL DEFAULT false,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_pending_entries_symbol ON pending_entries (symbol);
CREATE INDEX IF NOT EXISTS idx_pending_entries_confirmed ON pending_entries (confirmed) WHERE NOT confirmed;

ALTER TABLE pending_entries ENABLE ROW LEVEL SECURITY;

-- 3. broker_execution_log — Audit trail for broker orders (broker_execution/main.py)
CREATE TABLE IF NOT EXISTS broker_execution_log (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    event_type TEXT NOT NULL,
    request_payload JSONB,
    response_payload JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_broker_exec_log_event ON broker_execution_log (event_type, created_at DESC);

ALTER TABLE broker_execution_log ENABLE ROW LEVEL SECURITY;

-- 4. api_access_log — Authentication audit trail (shared/auth.py)
CREATE TABLE IF NOT EXISTS api_access_log (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    api_key_id UUID,
    endpoint TEXT NOT NULL,
    method TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    ip_address TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_api_access_log_time ON api_access_log (created_at DESC);

ALTER TABLE api_access_log ENABLE ROW LEVEL SECURITY;

-- 5. funding_rate_cache — Binance funding rate cache (funding_rate_fetcher.py)
CREATE TABLE IF NOT EXISTS funding_rate_cache (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    symbol TEXT NOT NULL UNIQUE,
    funding_rate NUMERIC NOT NULL,
    annualized_rate NUMERIC NOT NULL,
    next_funding_time TIMESTAMPTZ,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE funding_rate_cache ENABLE ROW LEVEL SECURITY;

-- 6. mtf_reports — Multi-timeframe analysis reports (technical_analysis/main.py)
CREATE TABLE IF NOT EXISTS mtf_reports (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    symbol TEXT NOT NULL,
    asset_type TEXT NOT NULL DEFAULT 'crypto',
    parent_scan_id UUID NOT NULL,
    timeframe TEXT NOT NULL,
    direction TEXT,
    confidence NUMERIC,
    rsi NUMERIC,
    macd_histogram NUMERIC,
    ema9 NUMERIC,
    ema21 NUMERIC,
    ema50 NUMERIC,
    adx NUMERIC,
    current_price NUMERIC,
    pattern_score NUMERIC,
    technical_report_id UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_mtf_reports_scan ON mtf_reports (parent_scan_id);

ALTER TABLE mtf_reports ENABLE ROW LEVEL SECURITY;

-- 7. asset_correlations — Correlation cache between assets (correlation_checker.py)
CREATE TABLE IF NOT EXISTS asset_correlations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    symbol_a TEXT NOT NULL,
    symbol_b TEXT NOT NULL,
    correlation_coefficient NUMERIC NOT NULL,
    period_days INTEGER NOT NULL DEFAULT 30,
    calculated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (symbol_a, symbol_b)
);

CREATE INDEX IF NOT EXISTS idx_asset_corr_symbols ON asset_correlations (symbol_a, symbol_b);

ALTER TABLE asset_correlations ENABLE ROW LEVEL SECURITY;

-- 8. strategy_recommendations — Weekly strategy recommendations (weekly_strategy_analyzer.py)
CREATE TABLE IF NOT EXISTS strategy_recommendations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    symbol TEXT NOT NULL,
    asset_type TEXT,
    recommendation TEXT NOT NULL,
    confidence NUMERIC,
    reason TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_strategy_rec_symbol ON strategy_recommendations (symbol, created_at DESC);

ALTER TABLE strategy_recommendations ENABLE ROW LEVEL SECURITY;
