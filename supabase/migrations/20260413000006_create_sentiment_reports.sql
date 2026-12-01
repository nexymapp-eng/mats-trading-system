-- Migration: Create sentiment_reports table
-- Feature: 003-database-shared-infra
-- Dependencies: assets

CREATE TABLE IF NOT EXISTS sentiment_reports (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    symbol TEXT NOT NULL,
    news_count INT DEFAULT 0,
    news_item_ids UUID[],
    avg_credibility DECIMAL(5,2),
    sentiment TEXT NOT NULL CHECK (sentiment IN ('very_bullish', 'bullish', 'neutral', 'bearish', 'very_bearish')),
    sentiment_score DECIMAL(5,2) CHECK (sentiment_score >= -100 AND sentiment_score <= 100),
    key_events JSONB DEFAULT '[]',
    ai_summary TEXT,
    confidence DECIMAL(5,2) CHECK (confidence >= 0 AND confidence <= 100),
    created_at TIMESTAMPTZ DEFAULT now() NOT NULL
);

CREATE INDEX idx_sentiment_reports_symbol ON sentiment_reports (symbol);
CREATE INDEX idx_sentiment_reports_created_at ON sentiment_reports (created_at DESC);