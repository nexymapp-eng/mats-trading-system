-- Migration: Create performance_metrics table
-- Feature: 003-database-shared-infra
-- Dependencies: portfolio

CREATE TABLE IF NOT EXISTS performance_metrics (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    portfolio_id UUID NOT NULL REFERENCES portfolio(id) ON DELETE CASCADE,
    period TEXT NOT NULL CHECK (period IN ('daily', 'weekly', 'monthly')),
    period_start DATE NOT NULL,
    total_trades INT DEFAULT 0,
    winning_trades INT DEFAULT 0,
    losing_trades INT DEFAULT 0,
    win_rate DECIMAL(5,2),
    total_pnl DECIMAL(18,2),
    sharpe_ratio DECIMAL(8,4),
    max_drawdown DECIMAL(8,4),
    avg_trade_duration_hours DECIMAL(8,2),
    created_at TIMESTAMPTZ DEFAULT now() NOT NULL
);

CREATE INDEX idx_performance_metrics_portfolio_id ON performance_metrics (portfolio_id);
CREATE INDEX idx_performance_metrics_period ON performance_metrics (period, period_start DESC);