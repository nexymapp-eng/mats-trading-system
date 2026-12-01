-- Update asset_type CHECK to support Gulf stocks
-- Date: 2026-04-20
-- Splits "stock" into "us_stock" and "gulf_stock" for explicit routing

ALTER TABLE assets
  DROP CONSTRAINT IF EXISTS assets_asset_type_check;

ALTER TABLE assets
  ADD CONSTRAINT assets_asset_type_check
  CHECK (asset_type IN ('crypto', 'us_stock', 'gulf_stock'));

-- Add data_source column to track which API feeds each asset
ALTER TABLE assets
  ADD COLUMN IF NOT EXISTS data_source TEXT
  CHECK (data_source IN ('binance', 'yfinance', 'marketaux', 'sahmk'));

COMMENT ON COLUMN assets.data_source IS
  'Primary data source. Gulf stocks use marketaux (primary) or sahmk (fallback).';

-- Migrate existing rows
UPDATE assets SET asset_type = 'us_stock'    WHERE asset_type = 'stock';
UPDATE assets SET data_source = 'binance'    WHERE asset_type = 'crypto';
UPDATE assets SET data_source = 'yfinance'   WHERE asset_type = 'us_stock';
UPDATE assets SET data_source = 'marketaux'  WHERE asset_type = 'gulf_stock';
