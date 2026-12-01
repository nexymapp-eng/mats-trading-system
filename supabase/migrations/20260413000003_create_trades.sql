-- Migration: Create trades table
-- Feature: 003-database-shared-infra
-- Dependencies: portfolio, assets

CREATE TABLE IF NOT EXISTS trades (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    portfolio_id UUID NOT NULL REFERENCES portfolio(id) ON DELETE CASCADE,
    asset_id UUID NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
    symbol TEXT NOT NULL,
    direction TEXT NOT NULL CHECK (direction IN ('buy', 'sell')),
    status TEXT NOT NULL CHECK (status IN ('open', 'closed', 'cancelled')),
    entry_price DECIMAL(18,8) NOT NULL,
    exit_price DECIMAL(18,8),
    quantity DECIMAL(18,8) NOT NULL,
    stop_loss DECIMAL(18,8) NOT NULL,
    take_profit DECIMAL(18,8),
    pnl DECIMAL(18,8),
    pnl_pct DECIMAL(8,4),
    technical_report_id UUID,
    sentiment_report_id UUID,
    shariah_check_id UUID,
    decision_score DECIMAL(5,2),
    decision_rationale TEXT,
    opened_at TIMESTAMPTZ DEFAULT now(),
    closed_at TIMESTAMPTZ
);

CREATE INDEX idx_trades_portfolio_id ON trades (portfolio_id);
CREATE INDEX idx_trades_asset_id ON trades (asset_id);
CREATE INDEX idx_trades_symbol ON trades (symbol);
CREATE INDEX idx_trades_status ON trades (status);