-- Migration: Create system_alerts table
-- Feature: 003-database-shared-infra
-- Dependencies: None (standalone)

CREATE TABLE IF NOT EXISTS system_alerts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    severity TEXT NOT NULL CHECK (severity IN ('critical', 'error', 'warning', 'info')),
    category TEXT NOT NULL CHECK (category IN ('agent_down', 'circuit_breaker', 'trade', 'system')),
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    agent_name TEXT,
    is_read BOOLEAN DEFAULT false,
    telegram_sent BOOLEAN DEFAULT false,
    created_at TIMESTAMPTZ DEFAULT now() NOT NULL
);

CREATE INDEX idx_system_alerts_severity ON system_alerts (severity);
CREATE INDEX idx_system_alerts_created_at ON system_alerts (created_at DESC);