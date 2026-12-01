-- Migration: Create news_items table
-- Feature: 003-database-shared-infra
-- Dependencies: None (standalone)

CREATE TABLE IF NOT EXISTS news_items (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source TEXT NOT NULL,
    source_tier INT CHECK (source_tier >= 1 AND source_tier <= 3),
    title TEXT NOT NULL,
    url TEXT,
    content_summary TEXT,
    symbols_mentioned TEXT[],
    published_at TIMESTAMPTZ,
    collected_at TIMESTAMPTZ DEFAULT now() NOT NULL,
    relevance_score DECIMAL(5,2) CHECK (relevance_score >= 0 AND relevance_score <= 100),
    credibility_score DECIMAL(5,2) CHECK (credibility_score >= 0 AND credibility_score <= 100)
);

CREATE INDEX idx_news_items_collected_at ON news_items (collected_at DESC);