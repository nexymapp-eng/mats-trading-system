-- Migration: Add version column for optimistic locking (FR-034)
-- Both portfolio and trades tables need a version column for concurrent-safe updates.

-- Add version to portfolio (default 1 for existing rows)
ALTER TABLE portfolio ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1;

-- Add version to trades (default 1 for existing rows)
ALTER TABLE trades ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1;

-- Add close_reason to trades if not exists (needed for manual close feature)
ALTER TABLE trades ADD COLUMN IF NOT EXISTS close_reason TEXT;

-- Add is_manual and operator_rationale columns if not exist (manual trade feature)
ALTER TABLE trades ADD COLUMN IF NOT EXISTS is_manual BOOLEAN DEFAULT false;
ALTER TABLE trades ADD COLUMN IF NOT EXISTS operator_rationale TEXT;