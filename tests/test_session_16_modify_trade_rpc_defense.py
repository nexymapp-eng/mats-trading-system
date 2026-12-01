"""SESSION 16 — Trade Modification RPC Defense (F14-1).

Validates that trade risk parameters (stop_loss / take_profit) are defended
at the database level, so that bypassing the frontend and calling the
modify path directly cannot inject invalid values (zero / negative /
NaN / Infinity), silently clear SL/TP via explicit nulls, or modify a
closed / cancelled trade.

DB integration environment is not available in this session — the RPC and
trigger logic is verified statically against the migration file, and the
pydantic request model is verified behaviorally. Live PostgreSQL/RPC proof
is marked as integration tests (see test_session_16_integration_modify_trade_rpc.py)
and is REQUIRED in SESSION 18.
"""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from shared.models import TradeModifyRequest

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = ROOT / "supabase" / "migrations"
SESSION16_MIGRATION = (
    MIGRATIONS_DIR / "20260829000001_session16_modify_trade_rpc_defense.sql"
)

VALID_RATIONALE = "Tighten stop after resistance rejection test"


@pytest.fixture(scope="module")
def session16_sql() -> str:
    return SESSION16_MIGRATION.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Migration structure
# ---------------------------------------------------------------------------


def test_session16_migration_exists(session16_sql: str) -> None:
    assert SESSION16_MIGRATION.exists(), "SESSION 16 migration file is missing"


def test_migration_sorts_after_predecessor() -> None:
    """SESSION 16 migration replays after the session-11 migration it follows.

    The original assertion required this file to sort LAST in the migrations
    directory, which any newer migration breaks by design (AUDIT P0-2). The
    durable invariant: the session-16 file exists and sorts after its actual
    predecessor.
    """
    names = sorted(p.name for p in MIGRATIONS_DIR.glob("*.sql"))
    session11 = "20260828000001_session11_schema_integrity.sql"
    session16 = "20260829000001_session16_modify_trade_rpc_defense.sql"
    assert session16 in names, "SESSION 16 migration file is missing"
    assert session11 in names, "SESSION 11 predecessor migration file is missing"
    assert names.index(session11) < names.index(session16), (
        "SESSION 16 migration must replay after its session-11 predecessor"
    )


def test_check_constraints_reject_non_positive_and_non_finite(
    session16_sql: str,
) -> None:
    # isfinite is mandatory: in PostgreSQL numeric, NaN > 0 evaluates to TRUE.
    assert "trades_stop_loss_valid_check" in session16_sql
    assert "trades_take_profit_valid_check" in session16_sql
    assert re.search(r"stop_loss > 0 AND isfinite\(stop_loss\)", session16_sql), (
        "stop_loss CHECK must combine > 0 with isfinite (NaN/Infinity guard)"
    )
    assert re.search(
        r"take_profit IS NULL OR \(take_profit > 0 AND isfinite\(take_profit\)\)",
        session16_sql,
    ), "take_profit CHECK must allow NULL but reject non-positive/non-finite"


def test_constraints_are_replayable(session16_sql: str) -> None:
    # Idempotent DO-block guards instead of bare ALTER TABLE ... ADD CONSTRAINT.
    assert "pg_catalog.pg_constraint" in session16_sql
    assert session16_sql.count("ADD CONSTRAINT") == 2
    assert "CREATE OR REPLACE FUNCTION" in session16_sql
    assert "DROP TRIGGER IF EXISTS trg_trades_risk_params_guard" in session16_sql


def test_trigger_blocks_sl_tp_change_on_non_open_trade(
    session16_sql: str,
) -> None:
    assert "BEFORE UPDATE ON public.trades" in session16_sql
    assert "OLD.status <> 'open' OR NEW.status <> 'open'" in session16_sql, (
        "SL/TP may only change while the trade is open (old AND new status)"
    )


# ---------------------------------------------------------------------------
# RPC defensive validation
# ---------------------------------------------------------------------------


def test_rpc_exists_and_is_service_role_only(session16_sql: str) -> None:
    assert "CREATE OR REPLACE FUNCTION public.modify_trade(p_payload JSONB)" in (
        session16_sql
    )
    assert (
        "REVOKE ALL ON FUNCTION public.modify_trade(JSONB) FROM anon, authenticated"
        in session16_sql
    )
    assert re.search(
        r"GRANT EXECUTE ON FUNCTION public\.modify_trade\(JSONB\) TO service_role",
        session16_sql,
    ), "modify_trade must be granted to service_role only"


def test_rpc_rejects_explicit_null_sl_tp(session16_sql: str) -> None:
    # NULL semantics: explicit null must be rejected, not treated as a clear.
    assert re.search(r"jsonb_typeof\(p_payload->'stop_loss'\) = 'null'", session16_sql)
    assert re.search(
        r"jsonb_typeof\(p_payload->'take_profit'\) = 'null'", session16_sql
    )
    assert "explicit NULL stop_loss is not allowed" in session16_sql
    assert "explicit NULL take_profit is not allowed" in session16_sql


def test_rpc_preserves_partial_modification(session16_sql: str) -> None:
    # Omitted keys leave the field unchanged (COALESCE update semantics).
    assert "stop_loss    = COALESCE(v_new_sl, stop_loss)" in session16_sql
    assert "take_profit  = COALESCE(v_new_tp, take_profit)" in session16_sql
    assert "at least one of stop_loss or take_profit must be provided" in (
        session16_sql
    )


def test_rpc_validates_finite_positive_values(session16_sql: str) -> None:
    assert re.search(r"NOT isfinite\(v_new_sl\) OR v_new_sl <= 0", session16_sql), (
        "RPC must reject stop_loss that is non-finite or <= 0"
    )
    assert re.search(r"NOT isfinite\(v_new_tp\) OR v_new_tp <= 0", session16_sql), (
        "RPC must reject take_profit that is non-finite or <= 0"
    )


def test_rpc_validates_existence_status_and_version(session16_sql: str) -> None:
    assert "trade % not found" in session16_sql
    assert "v_trade.status <> 'open'" in session16_sql
    assert "cannot modify a % trade" in session16_sql
    assert "v_trade.version IS DISTINCT FROM v_expected_version" in session16_sql
    assert "AND version = v_expected_version" in session16_sql, (
        "update must be guarded by the expected version (optimistic locking)"
    )


def test_rpc_rejects_malformed_input(session16_sql: str) -> None:
    assert "payload must be a JSON object" in session16_sql
    assert "trade_id is required and must be a UUID string" in session16_sql
    assert "trade_id is not a valid UUID" in session16_sql
    assert "expected_version is required and must be an integer" in session16_sql
    assert "rationale is required" in session16_sql


def test_rpc_writes_audit_row(session16_sql: str) -> None:
    assert "INSERT INTO public.trade_modifications" in session16_sql
    assert "field_modified" in session16_sql
    assert "'both'" in session16_sql
    assert "'stop_loss'" in session16_sql
    assert "'take_profit'" in session16_sql


def test_trades_table_has_no_legacy_sl_tp_clearing_path(session16_sql: str) -> None:
    # No statement in the migration sets SL/TP to NULL.
    assert not re.search(r"SET\s+stop_loss\s*=\s*NULL", session16_sql, re.I)
    assert not re.search(r"SET\s+take_profit\s*=\s*NULL", session16_sql, re.I)


# ---------------------------------------------------------------------------
# Pydantic request model (orchestrator entry point)
# ---------------------------------------------------------------------------


def _request(**kwargs: object) -> TradeModifyRequest:
    payload: dict[str, object] = {
        "expected_version": 3,
        "rationale": VALID_RATIONALE,
    }
    payload.update(kwargs)
    return TradeModifyRequest(**payload)  # pyright: ignore[reportArgumentType]


# 1. valid SL only
def test_valid_sl_only_is_accepted() -> None:
    req = _request(stop_loss="30500")
    assert req.new_stop_loss == Decimal("30500")
    assert req.new_take_profit is None


# 2. valid TP only
def test_valid_tp_only_is_accepted() -> None:
    req = _request(new_take_profit="33500")
    assert req.new_stop_loss is None
    assert req.new_take_profit == Decimal("33500")


# 3. valid SL + TP
def test_valid_sl_and_tp_is_accepted() -> None:
    req = _request(new_stop_loss="30500", new_take_profit="33500")
    assert req.new_stop_loss == Decimal("30500")
    assert req.new_take_profit == Decimal("33500")


# 4. SL = 0 -> reject
def test_zero_stop_loss_is_rejected() -> None:
    with pytest.raises(ValidationError):
        _request(stop_loss="0")


# 5. TP = 0 -> reject
def test_zero_take_profit_is_rejected() -> None:
    with pytest.raises(ValidationError):
        _request(new_take_profit="0")


# 6. negative SL -> reject
def test_negative_stop_loss_is_rejected() -> None:
    with pytest.raises(ValidationError):
        _request(stop_loss="-30500")


# 7. negative TP -> reject
def test_negative_take_profit_is_rejected() -> None:
    with pytest.raises(ValidationError):
        _request(new_take_profit="-33500")


# 8/9. non-finite values -> reject (NaN / Infinity can no longer slip through)
def test_nan_stop_loss_is_rejected() -> None:
    with pytest.raises(ValidationError):
        _request(stop_loss="NaN")


def test_infinity_take_profit_is_rejected() -> None:
    with pytest.raises(ValidationError):
        _request(new_take_profit="Infinity")


# 10/11. omitted SL/TP -> unchanged (model allows single-field edit, no error)
def test_omitted_fields_do_not_raise() -> None:
    req = _request(new_take_profit="33500")
    assert req.new_stop_loss is None  # omitted -> unchanged downstream


# 12. closed-trade rejection policy is enforced at the DB level (verified
#     statically above: trigger + RPC status check) and at the API level below.


def test_orchestrator_endpoint_rejects_closed_trades_statically() -> None:
    main_py = (ROOT / "agents" / "orchestrator" / "main.py").read_text(encoding="utf-8")
    assert 'trade.get("status") != "open"' in main_py
    assert "Cannot modify a closed trade" in main_py
    # SESSION 16: TP > 0 guard added next to the existing SL > 0 guard.
    assert "take_profit must be greater than 0" in main_py


# 14. unauthorized invocation -> RPC executable by service_role only
#     (verified statically via test_rpc_exists_and_is_service_role_only, and
#     behaviorally in the integration module).


# ---------------------------------------------------------------------------
# Frontend compatibility (static)
# ---------------------------------------------------------------------------


def test_frontend_never_sends_invalid_or_null_risk_params() -> None:
    actions = (
        ROOT / "frontend" / "src" / "lib" / "utils" / "tradeActions.ts"
    ).read_text(encoding="utf-8")
    assert "Number.isFinite(parsed) && parsed > 0" in actions, (
        "frontend must only include SL/TP keys for finite positive values"
    )
    assert "stop_loss: null" not in actions
    assert "take_profit: null" not in actions
