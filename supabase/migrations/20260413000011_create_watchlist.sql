-- Migration: Create watchlist table
-- Feature: 003-database-shared-infra
-- Dependencies: assets

CREATE TABLE IF NOT EXISTS watchlist (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    asset_id UUID NOT NULL UNIQUE REFERENCES assets(id) ON DELETE CASCADE,
    symbol TEXT NOT NULL,
    priority INT DEFAULT 0,
    scan_interval_minutes INT DEFAULT 15,
    last_scanned_at TIMESTAMPTZ,
    is_active BOOLEAN DEFAULT true,
    added_at TIMESTAMPTZ DEFAULT now() NOT NULL
);

CREATE INDEX idx_watchlist_symbol ON watchlist (symbol);
CREATE INDEX idx_watchlist_is_active ON watchlist (is_active);