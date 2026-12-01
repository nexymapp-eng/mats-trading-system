-- Migration: Add 'trade_filter' to system_alerts category constraint
-- The workflow engine logs filtered trades with category='trade_filter'
-- which wasn't in the original CHECK constraint.

ALTER TABLE system_alerts DROP CONSTRAINT IF EXISTS system_alerts_category_check;
ALTER TABLE system_alerts ADD CONSTRAINT system_alerts_category_check 
  CHECK (category IN ('agent_down', 'circuit_breaker', 'trade', 'trade_filter', 'system'));