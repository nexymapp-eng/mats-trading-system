-- ============================================================================
-- Migration: SESSION 16 — Trade Modification RPC Defense (F14-1)
-- ============================================================================
-- Purpose: Add database-level defensive validation for trade risk parameters
-- (stop_loss / take_profit) so that even if the frontend or the orchestrator
-- API is bypassed, invalid values (zero / negative / NaN / Infinity) can never
-- be written, and SL/TP can never be silently cleared or modified on a closed
-- or cancelled trade.
--
-- Layers added (all replayable / idempotent):
--   1. CHECK constraints on public.trades for stop_loss / take_profit.
--      NOTE: PostgreSQL numeric supports 'NaN' and 'Infinity', and
--      NaN > 0 evaluates to TRUE — therefore isfinite() is mandatory here.
--   2. BEFORE UPDATE trigger: SL/TP may only change while the trade is open
--      (both OLD.status and NEW.status must be 'open'). Closing/cancelling
--      a trade never touches SL/TP, so closures are unaffected.
--   3. RPC public.modify_trade(JSONB): defensive, service_role-only endpoint
--      that distinguishes omitted keys (no change) from explicit nulls
--      (rejected — clearing SL/TP is not an intended behavior), validates
--      values, enforces existence/status/version, and writes an audit row to
--      public.trade_modifications.
--
-- Policy (unchanged from the current system):
--   - Only open trades can be modified (orchestrator PATCH /trades/{id}/modify
--     already enforces this in Python; now also enforced in the database).
--   - Partial modification (SL only or TP only) remains allowed.
--   - Explicit NULL for stop_loss / take_profit is rejected.
-- ============================================================================

-- R2 fresh-replay repair: isfinite(numeric) exists in the Supabase postgres
-- distribution but NOT in vanilla PostgreSQL (which only ships isfinite for
-- date/timestamp/interval). Provide a public-schema shim so a sequential
-- replay on vanilla PostgreSQL succeeds. Unqualified calls resolve
-- pg_catalog-first, so on Supabase the system function keeps winning and this
-- shim is inert. Idempotent.
CREATE OR REPLACE FUNCTION public.isfinite(n numeric)
RETURNS boolean
LANGUAGE sql
IMMUTABLE
AS $fn$
    SELECT n IS NOT NULL
       AND n <> 'NaN'::numeric
       AND n <> 'Infinity'::numeric
       AND n <> '-Infinity'::numeric;
$fn$;

-- ---------------------------------------------------------------------------
-- PART 1: CHECK constraints — finite, positive SL/TP at the table level
-- ---------------------------------------------------------------------------

DO $$
DECLARE
  v_violations INTEGER;
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_catalog.pg_constraint
    WHERE conname = 'trades_stop_loss_valid_check'
      AND conrelid = 'public.trades'::regclass
  ) THEN
    SELECT count(*) INTO v_violations
    FROM public.trades
    WHERE NOT (stop_loss > 0 AND isfinite(stop_loss));

    IF v_violations > 0 THEN
      RAISE EXCEPTION
        'Cannot add trades_stop_loss_valid_check: % existing row(s) have stop_loss <= 0 or non-finite',
        v_violations;
    END IF;

    ALTER TABLE public.trades
      ADD CONSTRAINT trades_stop_loss_valid_check
      CHECK (stop_loss > 0 AND isfinite(stop_loss));
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM pg_catalog.pg_constraint
    WHERE conname = 'trades_take_profit_valid_check'
      AND conrelid = 'public.trades'::regclass
  ) THEN
    SELECT count(*) INTO v_violations
    FROM public.trades
    WHERE take_profit IS NOT NULL
      AND NOT (take_profit > 0 AND isfinite(take_profit));

    IF v_violations > 0 THEN
      RAISE EXCEPTION
        'Cannot add trades_take_profit_valid_check: % existing row(s) have take_profit <= 0 or non-finite',
        v_violations;
    END IF;

    ALTER TABLE public.trades
      ADD CONSTRAINT trades_take_profit_valid_check
      CHECK (take_profit IS NULL OR (take_profit > 0 AND isfinite(take_profit)));
  END IF;
END
$$;

-- ---------------------------------------------------------------------------
-- PART 2: BEFORE UPDATE trigger — SL/TP only modifiable on open trades
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION public.enforce_trade_risk_param_update()
RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = public, pg_catalog
AS $$
BEGIN
  IF NEW.stop_loss IS DISTINCT FROM OLD.stop_loss
     OR NEW.take_profit IS DISTINCT FROM OLD.take_profit THEN

    -- Policy enforcement (matches orchestrator behavior): only open trades
    -- may have their risk parameters modified.
    IF OLD.status <> 'open' OR NEW.status <> 'open' THEN
      RAISE EXCEPTION
        'trades risk parameters (SL/TP) may only be modified while the trade is open (status: % -> %)',
        OLD.status, NEW.status
        USING ERRCODE = '23514';
    END IF;

    -- Defensive value validation (defense in depth on top of CHECKs).
    IF NEW.stop_loss IS NULL OR NOT isfinite(NEW.stop_loss) OR NEW.stop_loss <= 0 THEN
      RAISE EXCEPTION
        'trades.stop_loss must be a finite value > 0 (got %)', NEW.stop_loss
        USING ERRCODE = '23514';
    END IF;

    IF NEW.take_profit IS NOT NULL
       AND (NOT isfinite(NEW.take_profit) OR NEW.take_profit <= 0) THEN
      RAISE EXCEPTION
        'trades.take_profit must be a finite value > 0 (got %)', NEW.take_profit
        USING ERRCODE = '23514';
    END IF;
  END IF;

  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_trades_risk_params_guard ON public.trades;

CREATE TRIGGER trg_trades_risk_params_guard
  BEFORE UPDATE ON public.trades
  FOR EACH ROW
  EXECUTE FUNCTION public.enforce_trade_risk_param_update();

-- ---------------------------------------------------------------------------
-- PART 3: RPC public.modify_trade(JSONB) — defensive modification endpoint
-- ---------------------------------------------------------------------------
-- Single JSONB parameter is intentional: PostgREST cannot distinguish an
-- omitted key from an explicit JSON null for scalar parameters, but inside a
-- jsonb payload we can (via the '?' existence operator + jsonb_typeof).
--
-- Semantics:
--   omitted "stop_loss"/"take_profit"   -> field unchanged (partial modify OK)
--   explicit null stop_loss/take_profit -> REJECTED (clearing not intended)
--   stop_loss <= 0 / non-finite         -> REJECTED
--   take_profit <= 0 / non-finite       -> REJECTED
--   unknown trade id                    -> REJECTED (P0002)
--   closed / cancelled trade            -> REJECTED
--   expected_version mismatch           -> REJECTED (40001, optimistic lock)
--   missing/short rationale             -> REJECTED (audit requirement)
--   success                             -> audit row in trade_modifications
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION public.modify_trade(p_payload JSONB)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_catalog
AS $$
DECLARE
  v_trade_id         UUID;
  v_trade            RECORD;
  v_expected_version INTEGER;
  v_new_sl           NUMERIC;
  v_new_tp           NUMERIC;
  v_final_sl         NUMERIC;
  v_final_tp         NUMERIC;
  v_new_version      INTEGER;
  v_rationale        TEXT;
  v_field_modified   TEXT;
BEGIN
  -- --- Payload shape --------------------------------------------------------
  IF p_payload IS NULL OR jsonb_typeof(p_payload) IS DISTINCT FROM 'object' THEN
    RAISE EXCEPTION 'modify_trade: payload must be a JSON object'
      USING ERRCODE = '22023';
  END IF;

  -- --- trade_id: required, string, valid UUID (malformed -> reject) ---------
  IF NOT (p_payload ? 'trade_id')
     OR jsonb_typeof(p_payload->'trade_id') IS DISTINCT FROM 'string' THEN
    RAISE EXCEPTION 'modify_trade: trade_id is required and must be a UUID string'
      USING ERRCODE = '22023';
  END IF;

  BEGIN
    v_trade_id := (p_payload->>'trade_id')::UUID;
  EXCEPTION
    WHEN invalid_text_representation THEN
      RAISE EXCEPTION 'modify_trade: trade_id is not a valid UUID'
        USING ERRCODE = '22023';
  END;

  -- --- expected_version: required integer (optimistic locking) --------------
  IF NOT (p_payload ? 'expected_version')
     OR jsonb_typeof(p_payload->'expected_version') IS DISTINCT FROM 'number' THEN
    RAISE EXCEPTION 'modify_trade: expected_version is required and must be an integer'
      USING ERRCODE = '22023';
  END IF;

  IF (p_payload->'expected_version')::text::numeric
     <> floor((p_payload->'expected_version')::text::numeric) THEN
    RAISE EXCEPTION 'modify_trade: expected_version must be an integer'
      USING ERRCODE = '22023';
  END IF;

  v_expected_version := (p_payload->>'expected_version')::INTEGER;

  -- --- rationale: required for audit trail -----------------------------------
  IF NOT (p_payload ? 'rationale')
     OR jsonb_typeof(p_payload->'rationale') IS DISTINCT FROM 'string'
     OR length(btrim(p_payload->>'rationale')) < 10 THEN
    RAISE EXCEPTION 'modify_trade: rationale is required (at least 10 characters)'
      USING ERRCODE = '22023';
  END IF;
  v_rationale := btrim(p_payload->>'rationale');

  -- --- NULL semantics: explicit null is a rejection, not a clear ------------
  IF p_payload ? 'stop_loss'
     AND jsonb_typeof(p_payload->'stop_loss') = 'null' THEN
    RAISE EXCEPTION 'modify_trade: explicit NULL stop_loss is not allowed (clearing SL is not supported)'
      USING ERRCODE = '22023';
  END IF;

  IF p_payload ? 'take_profit'
     AND jsonb_typeof(p_payload->'take_profit') = 'null' THEN
    RAISE EXCEPTION 'modify_trade: explicit NULL take_profit is not allowed (clearing TP is not supported)'
      USING ERRCODE = '22023';
  END IF;

  -- --- Value validation: must be JSON numbers, finite, > 0 -------------------
  IF p_payload ? 'stop_loss' THEN
    IF jsonb_typeof(p_payload->'stop_loss') IS DISTINCT FROM 'number' THEN
      RAISE EXCEPTION 'modify_trade: stop_loss must be a number'
        USING ERRCODE = '22023';
    END IF;
    v_new_sl := (p_payload->>'stop_loss')::NUMERIC;
    IF NOT isfinite(v_new_sl) OR v_new_sl <= 0 THEN
      RAISE EXCEPTION 'modify_trade: stop_loss must be a finite value > 0'
        USING ERRCODE = '22023';
    END IF;
  END IF;

  IF p_payload ? 'take_profit' THEN
    IF jsonb_typeof(p_payload->'take_profit') IS DISTINCT FROM 'number' THEN
      RAISE EXCEPTION 'modify_trade: take_profit must be a number'
        USING ERRCODE = '22023';
    END IF;
    v_new_tp := (p_payload->>'take_profit')::NUMERIC;
    IF NOT isfinite(v_new_tp) OR v_new_tp <= 0 THEN
      RAISE EXCEPTION 'modify_trade: take_profit must be a finite value > 0'
        USING ERRCODE = '22023';
    END IF;
  END IF;

  -- --- At least one field to modify (partial modification stays possible) ----
  IF v_new_sl IS NULL AND v_new_tp IS NULL THEN
    RAISE EXCEPTION 'modify_trade: at least one of stop_loss or take_profit must be provided'
      USING ERRCODE = '22023';
  END IF;

  -- --- Existence --------------------------------------------------------------
  SELECT * INTO v_trade FROM public.trades WHERE id = v_trade_id;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'modify_trade: trade % not found', v_trade_id
      USING ERRCODE = 'P0002';
  END IF;

  -- --- Status policy: only open trades can be modified ------------------------
  IF v_trade.status <> 'open' THEN
    RAISE EXCEPTION 'modify_trade: cannot modify a % trade', v_trade.status
      USING ERRCODE = '23514';
  END IF;

  -- --- Optimistic locking ------------------------------------------------------
  IF v_trade.version IS DISTINCT FROM v_expected_version THEN
    RAISE EXCEPTION 'modify_trade: trade was updated by another request (expected version %, current %)',
      v_expected_version, v_trade.version
      USING ERRCODE = '40001';
  END IF;

  -- --- Versioned update (fails on concurrent modification) --------------------
  UPDATE public.trades
     SET stop_loss    = COALESCE(v_new_sl, stop_loss),
         take_profit  = COALESCE(v_new_tp, take_profit),
         version      = version + 1,
         updated_at   = now()
   WHERE id = v_trade_id
     AND version = v_expected_version
  RETURNING stop_loss, take_profit, version
     INTO v_final_sl, v_final_tp, v_new_version;

  IF NOT FOUND THEN
    RAISE EXCEPTION 'modify_trade: trade was modified concurrently. Reload and retry.'
      USING ERRCODE = '40001';
  END IF;

  -- --- Audit trail (mandatory, same table the orchestrator uses) ---------------
  v_field_modified := CASE
    WHEN v_new_sl IS NOT NULL AND v_new_tp IS NOT NULL THEN 'both'
    WHEN v_new_sl IS NOT NULL THEN 'stop_loss'
    ELSE 'take_profit'
  END;

  INSERT INTO public.trade_modifications
    (trade_id, field_modified, old_value, new_value, rationale)
  VALUES
    (v_trade_id,
     v_field_modified,
     jsonb_build_object('stop_loss', v_trade.stop_loss, 'take_profit', v_trade.take_profit),
     jsonb_build_object('stop_loss', v_final_sl, 'take_profit', v_final_tp),
     v_rationale);

  RETURN jsonb_build_object(
    'trade_id',     v_trade_id,
    'stop_loss',    v_final_sl,
    'take_profit',  v_final_tp,
    'version',      v_new_version
  );
END;
$$;

-- Service-role only (matches open_trade_atomic / close_trade_atomic policy).
REVOKE ALL ON FUNCTION public.modify_trade(JSONB) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.modify_trade(JSONB) FROM anon, authenticated;
GRANT EXECUTE ON FUNCTION public.modify_trade(JSONB) TO service_role;

-- ---------------------------------------------------------------------------
-- PART 4: Comments
-- ---------------------------------------------------------------------------

COMMENT ON FUNCTION public.modify_trade(JSONB) IS
  'SESSION 16 / F14-1: defensive trade risk-parameter modification. Omitted fields are unchanged; explicit nulls, non-finite, zero or negative SL/TP values are rejected. Open trades only, optimistic locking via expected_version, audit row written to trade_modifications. Executable by service_role only.';

COMMENT ON CONSTRAINT trades_stop_loss_valid_check ON public.trades IS
  'SESSION 16 / F14-1: stop_loss must be finite and > 0 (isfinite rejects numeric NaN/Infinity).';

COMMENT ON CONSTRAINT trades_take_profit_valid_check ON public.trades IS
  'SESSION 16 / F14-1: take_profit must be NULL or finite and > 0 (isfinite rejects numeric NaN/Infinity).';

