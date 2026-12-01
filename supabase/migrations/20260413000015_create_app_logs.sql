-- Migration: Create app_logs table
-- Feature: 003-database-shared-infra
-- Dependencies: None (standalone)
-- Note: Separate from system_alerts — general operational logs go here.
-- system_alerts is reserved for alert-level events (agent down, circuit breaker, etc.)

CREATE TABLE IF NOT EXISTS app_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    agent_name TEXT NOT NULL,
    level TEXT NOT NULL CHECK (level IN ('DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL')),
    message TEXT NOT NULL,
    context JSONB DEFAULT '{}' NOT NULL,
    error_type TEXT,
    stack_trace TEXT,
    created_at TIMESTAMPTZ DEFAULT now() NOT NULL
);

-- Index for querying logs by agent and time
CREATE INDEX idx_app_logs_agent_time ON app_logs (agent_name, created_at DESC);

-- Index for querying logs by level and time
CREATE INDEX idx_app_logs_level ON app_logs (level, created_at DESC);

-- Retention: 90 days (cleanup job)