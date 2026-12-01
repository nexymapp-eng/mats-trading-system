-- Migration: Create shariah_classifications table
-- Feature: 003-database-shared-infra
-- Dependencies: assets

CREATE TABLE IF NOT EXISTS shariah_classifications (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    asset_id UUID NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
    symbol TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('halal', 'haram', 'unclassified')),
    classification_method TEXT CHECK (classification_method IN ('static_list', 'financial_filter', 'ai_classified')),
    confidence DECIMAL(5,2),
    reason TEXT NOT NULL,
    shariah_source TEXT,
    financial_ratios JSONB,
    classified_by TEXT DEFAULT 'system',
    created_at TIMESTAMPTZ DEFAULT now() NOT NULL
);

CREATE INDEX idx_shariah_classifications_asset_id ON shariah_classifications (asset_id);
CREATE INDEX idx_shariah_classifications_symbol ON shariah_classifications (symbol);
CREATE INDEX idx_shariah_classifications_status ON shariah_classifications (status);