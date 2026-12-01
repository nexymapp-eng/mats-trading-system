-- Migration: Expand system_alerts category CHECK to include all backend categories.
-- The existing constraint only allows ('agent_down','circuit_breaker','trade','trade_filter','system')
-- but the backend writes: smart_exit, trading_pause, cooldown, risk_management,
-- broker_execution, portfolio_reconciliation_drift, and model category includes more.

ALTER TABLE system_alerts
    DROP CONSTRAINT IF EXISTS system_alerts_category_check;

ALTER TABLE system_alerts
    ADD CONSTRAINT system_alerts_category_check
    CHECK (category IN (
        'agent_down',
        'circuit_breaker',
        'trade',
        'trade_filter',
        'system',
        'smart_exit',
        'trading_pause',
        'cooldown',
        'risk_management',
        'broker_execution',
        'broker_mismatch',
        'trade_execution',
        'portfolio_reconciliation_drift'
    ));
