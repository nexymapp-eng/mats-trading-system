-- Migration: Create assets table
-- Feature: 003-database-shared-infra
-- Dependencies: None (root entity)

CREATE TABLE IF NOT EXISTS assets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    symbol TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    asset_type TEXT NOT NULL CHECK (asset_type IN ('crypto', 'stock')),
    exchange TEXT,
    shariah_status TEXT DEFAULT 'unclassified' CHECK (shariah_status IN ('halal', 'haram', 'unclassified')),
    shariah_last_checked TIMESTAMPTZ,
    is_active BOOLEAN DEFAULT true,
    created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
    updated_at TIMESTAMPTZ DEFAULT now() NOT NULL
);

CREATE INDEX idx_assets_symbol ON assets (symbol);
CREATE INDEX idx_assets_asset_type ON assets (asset_type);
CREATE INDEX idx_assets_shariah_status ON assets (shariah_status);