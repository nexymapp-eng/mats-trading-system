-- Session P0-13 (FIX-A9): ai_advisory_log — Master-Plan §14.3 item 6, verbatim.
-- Reporting-only ledger: the advisor layer (core/advisor/) writes here and
-- nothing in the decision pipeline reads from it (constitution R7).
-- Append-only per §11.2: this file creates only; rows are inserted and
-- never rewritten.
CREATE TABLE IF NOT EXISTS ai_advisory_log (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  signal_id UUID, symbol TEXT,
  advisory_direction TEXT, advisory_confidence DECIMAL(5,2),
  why_wrong TEXT, created_at TIMESTAMPTZ DEFAULT now()
);
