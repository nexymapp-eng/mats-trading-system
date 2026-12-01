-- Migration: Add anon SELECT policies for core dashboard tables.
-- Without these, all Supabase anon (browser) queries return [] silently,
-- making the dashboard completely empty.

-- Core trading tables
ALTER TABLE IF EXISTS portfolio ENABLE ROW LEVEL SECURITY;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE policyname = 'anon_select_portfolio' AND tablename = 'portfolio') THEN
    CREATE POLICY anon_select_portfolio ON portfolio FOR SELECT TO anon USING (true);
  END IF;
END $$;

ALTER TABLE IF EXISTS trades ENABLE ROW LEVEL SECURITY;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE policyname = 'anon_select_trades' AND tablename = 'trades') THEN
    CREATE POLICY anon_select_trades ON trades FOR SELECT TO anon USING (true);
  END IF;
END $$;

ALTER TABLE IF EXISTS assets ENABLE ROW LEVEL SECURITY;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE policyname = 'anon_select_assets' AND tablename = 'assets') THEN
    CREATE POLICY anon_select_assets ON assets FOR SELECT TO anon USING (true);
  END IF;
END $$;

-- Analysis tables
ALTER TABLE IF EXISTS technical_reports ENABLE ROW LEVEL SECURITY;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE policyname = 'anon_select_technical_reports' AND tablename = 'technical_reports') THEN
    CREATE POLICY anon_select_technical_reports ON technical_reports FOR SELECT TO anon USING (true);
  END IF;
END $$;

ALTER TABLE IF EXISTS sentiment_reports ENABLE ROW LEVEL SECURITY;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE policyname = 'anon_select_sentiment_reports' AND tablename = 'sentiment_reports') THEN
    CREATE POLICY anon_select_sentiment_reports ON sentiment_reports FOR SELECT TO anon USING (true);
  END IF;
END $$;

ALTER TABLE IF EXISTS shariah_classifications ENABLE ROW LEVEL SECURITY;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE policyname = 'anon_select_shariah_classifications' AND tablename = 'shariah_classifications') THEN
    CREATE POLICY anon_select_shariah_classifications ON shariah_classifications FOR SELECT TO anon USING (true);
  END IF;
END $$;

-- System tables
ALTER TABLE IF EXISTS agent_status ENABLE ROW LEVEL SECURITY;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE policyname = 'anon_select_agent_status' AND tablename = 'agent_status') THEN
    CREATE POLICY anon_select_agent_status ON agent_status FOR SELECT TO anon USING (true);
  END IF;
END $$;

ALTER TABLE IF EXISTS agent_status_history ENABLE ROW LEVEL SECURITY;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE policyname = 'anon_select_agent_status_history' AND tablename = 'agent_status_history') THEN
    CREATE POLICY anon_select_agent_status_history ON agent_status_history FOR SELECT TO anon USING (true);
  END IF;
END $$;

ALTER TABLE IF EXISTS system_alerts ENABLE ROW LEVEL SECURITY;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE policyname = 'anon_select_system_alerts' AND tablename = 'system_alerts') THEN
    CREATE POLICY anon_select_system_alerts ON system_alerts FOR SELECT TO anon USING (true);
  END IF;
END $$;

ALTER TABLE IF EXISTS watchlist ENABLE ROW LEVEL SECURITY;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE policyname = 'anon_select_watchlist' AND tablename = 'watchlist') THEN
    CREATE POLICY anon_select_watchlist ON watchlist FOR SELECT TO anon USING (true);
  END IF;
END $$;

ALTER TABLE IF EXISTS app_logs ENABLE ROW LEVEL SECURITY;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE policyname = 'anon_select_app_logs' AND tablename = 'app_logs') THEN
    CREATE POLICY anon_select_app_logs ON app_logs FOR SELECT TO anon USING (true);
  END IF;
END $$;

ALTER TABLE IF EXISTS trade_partial_closes ENABLE ROW LEVEL SECURITY;
DO $$ BEGIN
  -- F11-2: trade_partial_closes is only created later by
  -- 20260727000001_broker_readiness_p0, so it does NOT exist yet on a fresh
  -- sequential replay. Guard with to_regclass to keep the chain replayable;
  -- the policy is re-asserted by 20260727000001 once the table exists.
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE policyname = 'anon_select_trade_partial_closes' AND tablename = 'trade_partial_closes') THEN
    IF to_regclass('public.trade_partial_closes') IS NOT NULL THEN
      CREATE POLICY anon_select_trade_partial_closes ON trade_partial_closes FOR SELECT TO anon USING (true);
    END IF;
  END IF;
END $$;

ALTER TABLE IF EXISTS performance_metrics ENABLE ROW LEVEL SECURITY;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE policyname = 'anon_select_performance_metrics' AND tablename = 'performance_metrics') THEN
    CREATE POLICY anon_select_performance_metrics ON performance_metrics FOR SELECT TO anon USING (true);
  END IF;
END $$;

ALTER TABLE IF EXISTS news_items ENABLE ROW LEVEL SECURITY;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE policyname = 'anon_select_news_items' AND tablename = 'news_items') THEN
    CREATE POLICY anon_select_news_items ON news_items FOR SELECT TO anon USING (true);
  END IF;
END $$;

ALTER TABLE IF EXISTS ohlcv_cache ENABLE ROW LEVEL SECURITY;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE policyname = 'anon_select_ohlcv_cache' AND tablename = 'ohlcv_cache') THEN
    CREATE POLICY anon_select_ohlcv_cache ON ohlcv_cache FOR SELECT TO anon USING (true);
  END IF;
END $$;

ALTER TABLE IF EXISTS ai_response_cache ENABLE ROW LEVEL SECURITY;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE policyname = 'anon_select_ai_response_cache' AND tablename = 'ai_response_cache') THEN
    CREATE POLICY anon_select_ai_response_cache ON ai_response_cache FOR SELECT TO anon USING (true);
  END IF;
END $$;
