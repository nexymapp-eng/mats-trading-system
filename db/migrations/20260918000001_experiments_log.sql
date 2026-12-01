-- ============================================================================
-- MATS core-v2 — experiments_log (session P1-5; FIX-C8 + §6.4-3 + §14.3-4)
-- ============================================================================
-- Governing text (P1-5 step 1, verbatim): "migration: جدول experiments_log
-- بمخطط §14.3 (experiment_date, changed_param, old/new, reason، فرضية معلنة
-- مسبقاً، oos_result، verdict ∈ adopted|rejected)". Master-Plan §2.3 FIX-C8:
-- "كل صف تجربة يحمل فرضية مكتوبة مسبقاً"; §6.4-3 + R10: no experiment runs
-- without a pre-declared hypothesis, and the run command must refuse.
--
-- Design note (session P1-5 report §2, H5 decision): §14.3-4 sketches ONE
-- row per experiment, but R6 + §4.4-2 make this table append-only (mats_app
-- holds no UPDATE/DELETE — the default ACLs of 20260914150000 cover this
-- table the moment the owner role creates it). Filling a result into the
-- same row would need an UPDATE, so each experiment is TWO appends sharing
-- experiment_id:
--   row_kind='declaration' — the pre-registered hypothesis, written BEFORE
--       any run, never mutated; is_result/oos_result/verdict/completed_at
--       are structurally NULL for it.
--   row_kind='result' — one append after the run; declaration_id points at
--       the declaration, the hypothesis is copied verbatim (FIX-C8 literal:
--       every experiment row carries the hypothesis), and EXACTLY ONE of
--       is_result (In-Sample metrics — P1-5 additive column) or oos_result
--       (§14.3: the G1-v2 fourteen-condition JSON) is present.
-- The is_result/oos_result split keeps the "OOS untouched" proof honest:
-- an In-Sample run can never fill an OOS-named column.
--
-- Pre-registration is a database property here, not just a command-flow
-- promise: the BEFORE INSERT trigger refuses any result row whose
-- declaration was not registered strictly earlier (FIX-C8 enforced at the
-- storage layer, like append-only is).
--
-- Idempotent (§4.4-1): IF NOT EXISTS / IF EXISTS / OR REPLACE only.
-- No roles, no grants, no policies in this file — the ACL story belongs to
-- 20260914150000_audit_append_only.sql.
-- ============================================================================

CREATE TABLE IF NOT EXISTS experiments_log (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    row_kind TEXT NOT NULL CHECK (row_kind IN ('declaration', 'result')),
    experiment_id TEXT NOT NULL,
    experiment_date DATE NOT NULL,
    changed_param TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT NOT NULL,
    reason TEXT NOT NULL,
    hypothesis TEXT NOT NULL,
    params_fingerprint TEXT NOT NULL,
    is_result JSONB,
    oos_result JSONB,
    verdict TEXT CHECK (verdict IN ('adopted', 'rejected')),
    report_path TEXT,
    declared_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ,
    declaration_id UUID REFERENCES experiments_log(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- A declaration row carries NO outcome and NO completion (the outcome
    -- arrives as its own append, never an update of this row).
    CONSTRAINT experiments_log_declaration_has_no_outcome CHECK (
        row_kind <> 'declaration'
        OR (
            is_result IS NULL
            AND oos_result IS NULL
            AND verdict IS NULL
            AND completed_at IS NULL
            AND declaration_id IS NULL
        )
    ),
    -- A result row completes exactly one declared experiment with exactly
    -- one result payload and a settled verdict.
    CONSTRAINT experiments_log_result_is_complete CHECK (
        row_kind <> 'result'
        OR (
            declaration_id IS NOT NULL
            AND verdict IS NOT NULL
            AND completed_at IS NOT NULL
            AND (
                (is_result IS NOT NULL AND oos_result IS NULL)
                OR (is_result IS NULL AND oos_result IS NOT NULL)
            )
        )
    )
);

-- The guard command looks experiments up by their shared handle.
CREATE INDEX IF NOT EXISTS idx_experiments_log_experiment_id
    ON experiments_log (experiment_id);

CREATE INDEX IF NOT EXISTS idx_experiments_log_row_kind
    ON experiments_log (row_kind);

-- FIX-C8 at the storage layer: a result may only reference a declaration
-- row that was registered strictly BEFORE the run completed.
CREATE OR REPLACE FUNCTION experiments_log_check_pre_registration()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM experiments_log
        WHERE id = NEW.declaration_id
          AND row_kind = 'declaration'
          AND declared_at < NEW.completed_at
    ) THEN
        RAISE EXCEPTION
            'result row must reference a declaration registered strictly earlier (FIX-C8)';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_experiments_log_pre_registration ON experiments_log;
CREATE TRIGGER trg_experiments_log_pre_registration
    BEFORE INSERT ON experiments_log
    FOR EACH ROW WHEN (NEW.row_kind = 'result')
    EXECUTE FUNCTION experiments_log_check_pre_registration();
