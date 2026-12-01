-- Migration: Create agent_status table
-- Feature: 003-database-shared-infra
-- Dependencies: None (standalone)
-- Note: Uses UPSERT pattern — one row per agent, updated in-place

CREATE TABLE IF NOT EXISTS agent_status (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    agent_name TEXT UNIQUE NOT NULL,
    agent_port INT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('running', 'stopped', 'degraded')),
    last_health_check TIMESTAMPTZ,
    response_time_ms INT,
    error_message TEXT,
    uptime_pct DECIMAL(5,2),
    consecutive_failures INT DEFAULT 0,
    updated_at TIMESTAMPTZ DEFAULT now() NOT NULL
);

-- Index for UPSERT lookups
CREATE INDEX idx_agent_status_agent_name ON agent_status (agent_name);