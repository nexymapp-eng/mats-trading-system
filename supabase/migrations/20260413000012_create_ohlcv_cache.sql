-- Migration: Create ohlcv_cache table
-- Feature: 003-database-shared-infra
-- Dependencies: None (standalone)

CREATE TABLE IF NOT EXISTS ohlcv_cache (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    symbol TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    open_time TIMESTAMPTZ NOT NULL,
    open DECIMAL(18,8) NOT NULL,
    high DECIMAL(18,8) NOT NULL,
    low DECIMAL(18,8) NOT NULL,
    close DECIMAL(18,8) NOT NULL,
    volume DECIMAL(24,8) NOT NULL,
    fetched_at TIMESTAMPTZ DEFAULT now() NOT NULL,

    -- Unique constraint: one candle per symbol/timeframe/open_time
    UNIQUE (symbol, timeframe, open_time)
);

CREATE INDEX idx_ohlcv_cache_symbol_timeframe ON ohlcv_cache (symbol, timeframe);
CREATE INDEX idx_ohlcv_cache_fetched_at ON ohlcv_cache (fetched_at DESC);

-- Retention: Delete records older than 7 days (cleanup job)