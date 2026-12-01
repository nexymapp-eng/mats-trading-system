-- ============================================================================
-- MATS core-v2 — shariah_reviews table + §7.5 seed (session P0-12, R8)
-- ============================================================================
-- R8 (constitution): no symbol trades — not even on paper — before a
-- documented human approval in shariah_reviews. "Unclassified = blocked"
-- is a structural rule, not a setting; the decision-path gate is
-- core/compliance/gate.py (fail-closed on any read failure).
--
-- Schema: Master-Plan §14.3 item 5 VERBATIM (column names, types, and the
-- status CHECK are not negotiable — H3).
--
-- Seed: Master-Plan §7.5 start list (10 symbols, inside the 8-12 cap):
--   * JPM / BAC → 'rejected': auto-excluded by the §7.5 static list
--     (conventional banks). The status carries the ban; source_url points
--     at the governing list. No human re-review is scheduled — a rejected
--     status blocks regardless of next_review_due.
--   * AAPL MSFT NVDA AMD XOM CVX KO PEP → 'needs_review': candidates
--     awaiting the MANDATORY human review (E-C). debt_ratio /
--     non_haram_income_ratio stay NULL until the reviewer fills them with
--     sourced numbers (§11.1: 10-K/10-Q or a screening provider).
--   * reviewed_by = 'system:P0-12' marks AUTOMATED SEEDS, not approvals:
--     no human reviewed anything yet and the seed contains zero 'approved'
--     rows — proving it in core/compliance/tests/test_shariah_reviews_migration.py.
--   * next_review_due = the seed date (2026-09-12): review due immediately;
--     the column is NOT NULL per §14.3 and inert for non-approved rows.
--
-- Append-only spirit (§11.2): this file only CREATEs and INSERTs — no
-- UPDATE, no DELETE, no ALTER. Corrections are new rows pointing at the
-- original (PK conflict → the gate stays fail-closed on the first status).
--
-- Idempotency (§4.4-1): IF NOT EXISTS + ON CONFLICT DO NOTHING — re-running
-- is a no-op. Naming (§4.4-1): YYYYMMDDHHMMSS_description.sql
-- ============================================================================

CREATE TABLE IF NOT EXISTS shariah_reviews (
  symbol TEXT PRIMARY KEY,
  status TEXT NOT NULL CHECK (status IN ('approved', 'rejected', 'needs_review')),
  debt_ratio DECIMAL(8,4), non_haram_income_ratio DECIMAL(8,4),
  source_url TEXT NOT NULL, reviewed_by TEXT NOT NULL,
  reviewed_at TIMESTAMPTZ DEFAULT now(),
  next_review_due DATE NOT NULL
);

-- §7.5 start list — automated seed (statuses above; human approval pending, E-C)
INSERT INTO shariah_reviews (symbol, status, source_url, reviewed_by, next_review_due) VALUES
  ('AAPL', 'needs_review', 'docs/MATS-Go-Live-Master-Plan.md#7.5', 'system:P0-12', DATE '2026-09-12'),
  ('MSFT', 'needs_review', 'docs/MATS-Go-Live-Master-Plan.md#7.5', 'system:P0-12', DATE '2026-09-12'),
  ('NVDA', 'needs_review', 'docs/MATS-Go-Live-Master-Plan.md#7.5', 'system:P0-12', DATE '2026-09-12'),
  ('AMD',  'needs_review', 'docs/MATS-Go-Live-Master-Plan.md#7.5', 'system:P0-12', DATE '2026-09-12'),
  ('XOM',  'needs_review', 'docs/MATS-Go-Live-Master-Plan.md#7.5', 'system:P0-12', DATE '2026-09-12'),
  ('CVX',  'needs_review', 'docs/MATS-Go-Live-Master-Plan.md#7.5', 'system:P0-12', DATE '2026-09-12'),
  ('KO',   'needs_review', 'docs/MATS-Go-Live-Master-Plan.md#7.5', 'system:P0-12', DATE '2026-09-12'),
  ('PEP',  'needs_review', 'docs/MATS-Go-Live-Master-Plan.md#7.5', 'system:P0-12', DATE '2026-09-12'),
  -- conventional banks: auto-excluded by the §7.5 static list (permanent)
  ('JPM',  'rejected',     'docs/MATS-Go-Live-Master-Plan.md#7.5', 'system:P0-12', DATE '2026-09-12'),
  ('BAC',  'rejected',     'docs/MATS-Go-Live-Master-Plan.md#7.5', 'system:P0-12', DATE '2026-09-12')
ON CONFLICT (symbol) DO NOTHING;
