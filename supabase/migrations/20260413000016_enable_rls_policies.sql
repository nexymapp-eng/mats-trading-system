-- Migration: Enable Row Level Security on all tables
-- Feature: 003-database-shared-infra
-- Dependencies: All 15 tables must exist before this migration runs
-- Note: Per Constitution Principle VII, RLS MUST be enabled on every table.
-- Service role full-access policy allows agents to operate freely on localhost.
-- Policies can be tightened for production without schema changes.

-- Enable RLS on all tables
ALTER TABLE assets ENABLE ROW LEVEL SECURITY;
ALTER TABLE portfolio ENABLE ROW LEVEL SECURITY;
ALTER TABLE trades ENABLE ROW LEVEL SECURITY;
ALTER TABLE technical_reports ENABLE ROW LEVEL SECURITY;
ALTER TABLE news_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE sentiment_reports ENABLE ROW LEVEL SECURITY;
ALTER TABLE shariah_classifications ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_status ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_status_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE system_alerts ENABLE ROW LEVEL SECURITY;
ALTER TABLE watchlist ENABLE ROW LEVEL SECURITY;
ALTER TABLE ohlcv_cache ENABLE ROW LEVEL SECURITY;
ALTER TABLE performance_metrics ENABLE ROW LEVEL SECURITY;
ALTER TABLE ai_response_cache ENABLE ROW LEVEL SECURITY;
ALTER TABLE app_logs ENABLE ROW LEVEL SECURITY;

-- Service role full-access policies (one per table)
CREATE POLICY "Service role full access" ON assets FOR ALL USING (auth.role() = 'service_role');
CREATE POLICY "Service role full access" ON portfolio FOR ALL USING (auth.role() = 'service_role');
CREATE POLICY "Service role full access" ON trades FOR ALL USING (auth.role() = 'service_role');
CREATE POLICY "Service role full access" ON technical_reports FOR ALL USING (auth.role() = 'service_role');
CREATE POLICY "Service role full access" ON news_items FOR ALL USING (auth.role() = 'service_role');
CREATE POLICY "Service role full access" ON sentiment_reports FOR ALL USING (auth.role() = 'service_role');
CREATE POLICY "Service role full access" ON shariah_classifications FOR ALL USING (auth.role() = 'service_role');
CREATE POLICY "Service role full access" ON agent_status FOR ALL USING (auth.role() = 'service_role');
CREATE POLICY "Service role full access" ON agent_status_history FOR ALL USING (auth.role() = 'service_role');
CREATE POLICY "Service role full access" ON system_alerts FOR ALL USING (auth.role() = 'service_role');
CREATE POLICY "Service role full access" ON watchlist FOR ALL USING (auth.role() = 'service_role');
CREATE POLICY "Service role full access" ON ohlcv_cache FOR ALL USING (auth.role() = 'service_role');
CREATE POLICY "Service role full access" ON performance_metrics FOR ALL USING (auth.role() = 'service_role');
CREATE POLICY "Service role full access" ON ai_response_cache FOR ALL USING (auth.role() = 'service_role');
CREATE POLICY "Service role full access" ON app_logs FOR ALL USING (auth.role() = 'service_role');