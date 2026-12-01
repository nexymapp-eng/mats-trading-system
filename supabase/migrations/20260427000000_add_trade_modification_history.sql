CREATE TABLE IF NOT EXISTS public.trade_modifications (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  trade_id UUID NOT NULL REFERENCES public.trades(id) ON DELETE CASCADE,
  field_modified TEXT NOT NULL CHECK (field_modified IN ('stop_loss', 'take_profit', 'both')),
  old_value JSONB NOT NULL,
  new_value JSONB NOT NULL,
  rationale TEXT NOT NULL,
  modified_at TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_trade_modifications_trade_id ON public.trade_modifications(trade_id);

ALTER TABLE public.trade_modifications ENABLE ROW LEVEL SECURITY;

CREATE POLICY "anon_select_modifications" ON public.trade_modifications
  FOR SELECT TO anon USING (true);

CREATE POLICY "anon_insert_modifications" ON public.trade_modifications
  FOR INSERT TO anon WITH CHECK (true);
