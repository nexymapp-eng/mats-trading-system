-- Migration: Create ai_response_cache table
-- Feature: 003-database-shared-infra
-- Dependencies: None (standalone)

CREATE TABLE IF NOT EXISTS ai_response_cache (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    cache_key TEXT UNIQUE NOT NULL,
    response_json JSONB NOT NULL,
    created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL
);

-- Index for cache lookup: WHERE cache_key = ? AND expires_at > now()
CREATE INDEX idx_ai_response_cache_key_expires ON ai_response_cache (cache_key, expires_at);

-- Cache key format: "{analysis_type}:{symbol}:{timeframe}"
-- Examples: "tech:BTCUSDT:4h", "sentiment:BTC", "shariah:AAPL"
-- Lookup: WHERE cache_key = $1 AND expires_at > now()
-- Store: UPSERT on cache_key (unique constraint)
-- Retention: Delete expired entries daily (cleanup job)