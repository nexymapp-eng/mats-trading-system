-- ============================================================================
-- R2 Release Validation finding: technical_reports persistence columns
-- ============================================================================
-- agents/technical_analysis/main.py (POST /analyze) inserts 17 fields into
-- technical_reports that no earlier migration creates. On the hosted dev DB
-- these columns existed as out-of-band drift; on a clean replay (Supabase db
-- reset from empty) the insert fails with PostgREST PGRST204 and the report
-- is never persisted ("Failed to persist technical report").
-- Fix: add the columns exactly as the code writes them (nullable, defaulted).
-- ============================================================================

ALTER TABLE public.technical_reports
    ADD COLUMN IF NOT EXISTS market_regime TEXT,
    ADD COLUMN IF NOT EXISTS bollinger_width DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS bollinger_width_avg DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS atr_avg_14 DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS atr_ratio DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS regime_score_adjustment DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS regime_details TEXT,
    ADD COLUMN IF NOT EXISTS vwap DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS vwap_distance_pct DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS vwap_score_adjustment DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS vwap_signal TEXT DEFAULT 'unavailable',
    ADD COLUMN IF NOT EXISTS mtf_alignment JSONB,
    ADD COLUMN IF NOT EXISTS mtf_score DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS mtf_score_adjustment DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS mtf_consensus TEXT DEFAULT 'unavailable',
    ADD COLUMN IF NOT EXISTS bullish_tf_count INTEGER,
    ADD COLUMN IF NOT EXISTS bearish_tf_count INTEGER;
