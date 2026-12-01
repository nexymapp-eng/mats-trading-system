-- Migration: Create technical_reports table
-- Feature: 003-database-shared-infra
-- Dependencies: assets

CREATE TABLE IF NOT EXISTS technical_reports (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    symbol TEXT NOT NULL,
    asset_type TEXT NOT NULL,
    timeframes TEXT[] NOT NULL,
    rsi DECIMAL(8,4),
    macd_value DECIMAL(18,8),
    macd_signal DECIMAL(18,8),
    macd_histogram DECIMAL(18,8),
    bollinger_upper DECIMAL(18,8),
    bollinger_middle DECIMAL(18,8),
    bollinger_lower DECIMAL(18,8),
    ema_9 DECIMAL(18,8),
    ema_21 DECIMAL(18,8),
    ema_50 DECIMAL(18,8),
    ema_200 DECIMAL(18,8),
    atr DECIMAL(18,8),
    adx DECIMAL(8,4),
    stochastic_rsi DECIMAL(8,4),
    volume_trend TEXT,
    patterns_detected JSONB DEFAULT '[]',
    fibonacci_levels JSONB DEFAULT '{}',
    support_levels DECIMAL(18,8)[],
    resistance_levels DECIMAL(18,8)[],
    ai_summary TEXT,
    direction TEXT CHECK (direction IN ('bullish', 'bearish', 'neutral')),
    confidence DECIMAL(5,2) CHECK (confidence >= 0 AND confidence <= 100),
    created_at TIMESTAMPTZ DEFAULT now() NOT NULL
);

CREATE INDEX idx_technical_reports_symbol ON technical_reports (symbol);
CREATE INDEX idx_technical_reports_created_at ON technical_reports (created_at DESC);