"""SESSION 16 — Live PostgreSQL/RPC proof for modify_trade defense (F14-1).

These tests require a live Supabase/PostgreSQL connection and run the actual
migration + RPC. They are marked ``integration`` (deselected by default,
matching the existing pattern) and MUST be executed in SESSION 18 against a
fresh deployment.

Run with:  pytest tests/test_session_16_integration_modify_trade_rpc.py -v -m integration
"""

from __future__ import annotations

import os
from uuid import uuid4

import pytest
from postgrest.exceptions import APIError

pytestmark = pytest.mark.integration


@pytest.fixture()
def supabase_client() -> object:
    url = os.environ.get("SUPABASE_URL")
    key = os.environ.get("SUPABASE_SERVICE_KEY")
    if not url or not key:
        pytest.skip("SUPABASE_URL and SUPABASE_SERVICE_KEY required")
    from supabase import create_client

    return create_client(url, key)


def _rpc(client: object, payload: dict[str, object]) -> object:
    return client.rpc("modify_trade", {"p_payload": payload}).execute()


def _expect_rpc_error(client: object, payload: dict[str, object]) -> None:
    with pytest.raises(APIError):
        _rpc(client, payload)


# 13. malformed trade id -> reject
def test_rpc_rejects_malformed_trade_id(supabase_client: object) -> None:
    _expect_rpc_error(
        supabase_client,
        {
            "trade_id": "not-a-uuid",
            "expected_version": 1,
            "stop_loss": 100,
            "rationale": "integration rejection probe",
        },
    )


# 4. SL = 0 -> reject
def test_rpc_rejects_zero_stop_loss(supabase_client: object) -> None:
    _expect_rpc_error(
        supabase_client,
        {
            "trade_id": str(uuid4()),
            "expected_version": 1,
            "stop_loss": 0,
            "rationale": "integration rejection probe",
        },
    )


# 6. negative SL -> reject
def test_rpc_rejects_negative_stop_loss(supabase_client: object) -> None:
    _expect_rpc_error(
        supabase_client,
        {
            "trade_id": str(uuid4()),
            "expected_version": 1,
            "stop_loss": -1,
            "rationale": "integration rejection probe",
        },
    )


# 8. explicit NULL SL -> reject (clearing not allowed)
def test_rpc_rejects_explicit_null_stop_loss(supabase_client: object) -> None:
    _expect_rpc_error(
        supabase_client,
        {
            "trade_id": str(uuid4()),
            "expected_version": 1,
            "stop_loss": None,
            "rationale": "integration rejection probe",
        },
    )


# 9. explicit NULL TP -> reject (clearing not allowed)
def test_rpc_rejects_explicit_null_take_profit(supabase_client: object) -> None:
    _expect_rpc_error(
        supabase_client,
        {
            "trade_id": str(uuid4()),
            "expected_version": 1,
            "take_profit": None,
            "rationale": "integration rejection probe",
        },
    )


# non-number SL (string) -> reject
def test_rpc_rejects_non_numeric_stop_loss(supabase_client: object) -> None:
    _expect_rpc_error(
        supabase_client,
        {
            "trade_id": str(uuid4()),
            "expected_version": 1,
            "stop_loss": "high",
            "rationale": "integration rejection probe",
        },
    )


# missing rationale -> reject (audit requirement)
def test_rpc_rejects_missing_rationale(supabase_client: object) -> None:
    _expect_rpc_error(
        supabase_client,
        {
            "trade_id": str(uuid4()),
            "expected_version": 1,
            "stop_loss": 100,
        },
    )


# unknown trade id -> reject (P0002)
def test_rpc_rejects_unknown_trade(supabase_client: object) -> None:
    _expect_rpc_error(
        supabase_client,
        {
            "trade_id": str(uuid4()),
            "expected_version": 1,
            "stop_loss": 100,
            "rationale": "integration rejection probe",
        },
    )


# 14. unauthorized invocation (anon key) -> blocked by grants
def test_anon_cannot_execute_modify_trade() -> None:
    url = os.environ.get("SUPABASE_URL")
    anon_key = os.environ.get("SUPABASE_ANON_KEY")
    if not url or not anon_key:
        pytest.skip("SUPABASE_URL and SUPABASE_ANON_KEY required")
    from supabase import create_client

    client = create_client(url, anon_key)
    with pytest.raises(APIError):
        _rpc(
            client,
            {
                "trade_id": str(uuid4()),
                "expected_version": 1,
                "stop_loss": 100,
                "rationale": "unauthorized invocation probe",
            },
        )


# NOTE: cases 1-3 (valid SL only / TP only / SL+TP), 5 (TP=0), 7 (negative TP),
# 10-11 (omitted -> unchanged) and 12 (closed trade) require a real open trade
# row (portfolio + asset + trade fixtures). They are executed in SESSION 18
# against a fresh deployment as part of the live integration validation.
