-- Migration: Create portfolio table
-- Feature: 003-database-shared-infra
-- Dependencies: None (root entity)

CREATE TABLE IF NOT EXISTS portfolio (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT DEFAULT 'default',
    initial_capital DECIMAL(18,2) NOT NULL,
    current_balance DECIMAL(18,2) NOT NULL,
    total_equity DECIMAL(18,2) NOT NULL,
    daily_pnl DECIMAL(18,2) DEFAULT 0,
    total_pnl DECIMAL(18,2) DEFAULT 0,
    is_trading_halted BOOLEAN DEFAULT false,
    halt_reason TEXT,
    created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
    updated_at TIMESTAMPTZ DEFAULT now() NOT NULL
);