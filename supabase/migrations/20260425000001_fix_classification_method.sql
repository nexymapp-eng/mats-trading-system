-- Migration: Expand shariah_classifications classification_method CHECK constraint
-- Date: 2026-04-25
-- Issue: classification_method_check fails for 'default' and missing 'data_unavailable' / 'manual'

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
  'manual'
));
