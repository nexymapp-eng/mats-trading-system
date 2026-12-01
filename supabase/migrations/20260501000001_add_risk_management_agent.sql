-- Migration: Add risk management agent schema and trade linkages
-- Feature: 008-mats-core-backend / risk-management

CREATE TABLE IF NOT EXISTS public.risk_assessments (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    symbol TEXT NOT NULL,
    asset_type TEXT,
    direction TEXT NOT NULL CHECK (direction IN ('buy', 'sell')),
    confidence_score DECIMAL(5,2),
    current_price DECIMAL(18,8),
    atr DECIMAL(18,8),
    atr_pct DECIMAL(8,4),
    volatility_class TEXT CHECK (volatility_class IN ('low', 'medium', 'high', 'extreme')),
    position_size_pct DECIMAL(8,6),
    recommended_capital DECIMAL(18,8),
    current_exposure_pct DECIMAL(8,4),
    portfolio_heat_pct DECIMAL(8,4),
    portfolio_heat_level TEXT CHECK (portfolio_heat_level IN ('cool', 'warm', 'hot', 'critical')),
    win_rate_last_10 DECIMAL(8,4),
    open_positions_count INTEGER DEFAULT 0,
    stop_loss DECIMAL(18,8),
    take_profit DECIMAL(18,8),
    sl_method TEXT,
    tp_method TEXT,
    risk_reward_ratio DECIMAL(8,4),
    risk_score DECIMAL(8,4),
    approved BOOLEAN NOT NULL DEFAULT true,
    rejection_reason TEXT,
    technical_report_id UUID,
    sentiment_report_id UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_risk_assessments_symbol ON public.risk_assessments(symbol);
CREATE INDEX IF NOT EXISTS idx_risk_assessments_created_at ON public.risk_assessments(created_at DESC);

CREATE TABLE IF NOT EXISTS public.trade_cooldowns (
    symbol TEXT PRIMARY KEY,
    trade_id UUID REFERENCES public.trades(id) ON DELETE SET NULL,
    closed_at TIMESTAMPTZ NOT NULL,
    cooldown_until TIMESTAMPTZ NOT NULL,
    cooldown_reason TEXT NOT NULL DEFAULT 'post_trade_cooldown',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_trade_cooldowns_trade_id ON public.trade_cooldowns(trade_id);
CREATE INDEX IF NOT EXISTS idx_trade_cooldowns_created_at ON public.trade_cooldowns(created_at DESC);

CREATE TABLE IF NOT EXISTS public.smart_exit_signals (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    trade_id UUID NOT NULL REFERENCES public.trades(id) ON DELETE CASCADE,
    symbol TEXT NOT NULL,
    recommendation TEXT NOT NULL CHECK (recommendation IN ('hold', 'reduce', 'exit_now')),
    signal_score INTEGER NOT NULL DEFAULT 0,
    triggered_exit BOOLEAN NOT NULL DEFAULT false,
    technical_report_id UUID,
    sentiment_report_id UUID,
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_smart_exit_signals_trade_id ON public.smart_exit_signals(trade_id);
CREATE INDEX IF NOT EXISTS idx_smart_exit_signals_symbol ON public.smart_exit_signals(symbol);
CREATE INDEX IF NOT EXISTS idx_smart_exit_signals_created_at ON public.smart_exit_signals(created_at DESC);

ALTER TABLE public.trades
    ADD COLUMN IF NOT EXISTS risk_assessment_id UUID REFERENCES public.risk_assessments(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS smart_exit_triggered BOOLEAN NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS smart_exit_signal_id UUID REFERENCES public.smart_exit_signals(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_trades_risk_assessment_id ON public.trades(risk_assessment_id);
CREATE INDEX IF NOT EXISTS idx_trades_smart_exit_signal_id ON public.trades(smart_exit_signal_id);

ALTER TABLE public.technical_reports
    ADD COLUMN IF NOT EXISTS pattern_score DECIMAL(8,4),
    ADD COLUMN IF NOT EXISTS pattern_summary TEXT,
    ADD COLUMN IF NOT EXISTS current_price DECIMAL(18,8),
    ADD COLUMN IF NOT EXISTS price_target_bullish DECIMAL(18,8),
    ADD COLUMN IF NOT EXISTS price_target_bearish DECIMAL(18,8),
    ADD COLUMN IF NOT EXISTS trend_strength TEXT;

ALTER TABLE public.risk_assessments ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.trade_cooldowns ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.smart_exit_signals ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "Service role full access" ON public.risk_assessments;
CREATE POLICY "Service role full access"
    ON public.risk_assessments
    FOR ALL
    USING (auth.role() = 'service_role')
    WITH CHECK (auth.role() = 'service_role');

DROP POLICY IF EXISTS "Service role full access" ON public.trade_cooldowns;
CREATE POLICY "Service role full access"
    ON public.trade_cooldowns
    FOR ALL
    USING (auth.role() = 'service_role')
    WITH CHECK (auth.role() = 'service_role');

DROP POLICY IF EXISTS "Service role full access" ON public.smart_exit_signals;
CREATE POLICY "Service role full access"
    ON public.smart_exit_signals
    FOR ALL
    USING (auth.role() = 'service_role')
    WITH CHECK (auth.role() = 'service_role');

DROP POLICY IF EXISTS "anon_select_risk_assessments" ON public.risk_assessments;
CREATE POLICY "anon_select_risk_assessments"
    ON public.risk_assessments
    FOR SELECT
    TO anon, authenticated
    USING (true);

DROP POLICY IF EXISTS "anon_insert_risk_assessments" ON public.risk_assessments;
CREATE POLICY "anon_insert_risk_assessments"
    ON public.risk_assessments
    FOR INSERT
    TO anon, authenticated
    WITH CHECK (true);

DROP POLICY IF EXISTS "anon_select_trade_cooldowns" ON public.trade_cooldowns;
CREATE POLICY "anon_select_trade_cooldowns"
    ON public.trade_cooldowns
    FOR SELECT
    TO anon, authenticated
    USING (true);

DROP POLICY IF EXISTS "anon_insert_trade_cooldowns" ON public.trade_cooldowns;
CREATE POLICY "anon_insert_trade_cooldowns"
    ON public.trade_cooldowns
    FOR INSERT
    TO anon, authenticated
    WITH CHECK (true);

DROP POLICY IF EXISTS "anon_select_smart_exit_signals" ON public.smart_exit_signals;
CREATE POLICY "anon_select_smart_exit_signals"
    ON public.smart_exit_signals
    FOR SELECT
    TO anon, authenticated
    USING (true);

DROP POLICY IF EXISTS "anon_insert_smart_exit_signals" ON public.smart_exit_signals;
CREATE POLICY "anon_insert_smart_exit_signals"
    ON public.smart_exit_signals
    FOR INSERT
    TO anon, authenticated
    WITH CHECK (true);

GRANT SELECT, INSERT ON TABLE public.risk_assessments TO anon, authenticated;
GRANT SELECT, INSERT ON TABLE public.trade_cooldowns TO anon, authenticated;
GRANT SELECT, INSERT ON TABLE public.smart_exit_signals TO anon, authenticated;
