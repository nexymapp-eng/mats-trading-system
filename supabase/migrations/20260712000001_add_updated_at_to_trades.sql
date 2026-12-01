-- Migration: Add updated_at to trades table
-- Purpose: Fix close_trade_atomic failing with 'column updated_at does not exist'
-- Date: 2026-07-12

ALTER TABLE public.trades
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ DEFAULT now() NOT NULL;
