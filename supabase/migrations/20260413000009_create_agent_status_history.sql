-- Migration: Create agent_status_history table
-- Feature: 003-database-shared-infra
-- Dependencies: None (transitions only)
-- Note: Records status transitions only, not every health check

CREATE TABLE IF NOT EXISTS agent_status_history (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    agent_name TEXT NOT NULL,
    previous_status TEXT CHECK (previous_status IN ('running', 'stopped', 'degraded')),
    new_status TEXT NOT NULL CHECK (new_status IN ('running', 'stopped', 'degraded')),
    error_message TEXT,
    changed_at TIMESTAMPTZ DEFAULT now() NOT NULL
);

CREATE INDEX idx_agent_status_history_agent_name ON agent_status_history (agent_name);
CREATE INDEX idx_agent_status_history_changed_at ON agent_status_history (changed_at DESC);

-- Retention: Delete records older than 7 days (cleanup job)