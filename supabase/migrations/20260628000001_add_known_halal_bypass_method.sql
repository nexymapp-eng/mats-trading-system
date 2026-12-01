-- Migration: Add 'known_halal_bypass' to shariah_classifications.classification_method CHECK constraint
-- Date: 2026-06-28
-- Issue: classifier.py returns 'known_halal_bypass' for known-halal stocks when financial data
--        is unavailable, but the DB constraint doesn't include it, causing caching failures.

ALTER TABLE public.shariah_classifications
DROP CONSTRAINT IF EXISTS shariah_classifications_classification_method_check;

ALTER TABLE public.shariah_classifications
ADD CONSTRAINT shariah_classifications_classification_method_check
CHECK (classification_method IN (
  'static_list',
  'financial_filter',
  'ai_classified',
  'data_unavailable',
  'default',
  'manual',
  'known_halal_bypass'
));
