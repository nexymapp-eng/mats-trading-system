"""Unit tests for pending_trades audit-fallback (post-replay-removal)."""

from __future__ import annotations

import json
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

import pytest

from agents.orchestrator.pending_trades import (
    get_pending_count,
    validate_pending_file,
    write_pending,
)

# Async tests are marked individually; sync helpers must not carry the
# asyncio mark (pytest warns when a non-async function is marked asyncio).

# Mirrors the PendingTrade model dump written by write_pending(): the trade id
# is DB-generated (never in the payload), and validated_at is always present.
VALID_PAYLOAD = {
    "symbol": "BTCUSDT",
    "direction": "buy",
    "entry_price": 50000.0,
    "quantity": 0.04,
    "stop_loss": 48500.0,
    "take_profit": 53000.0,
    "shariah_check_id": str(uuid4()),
    "technical_report_id": str(uuid4()),
    "sentiment_report_id": str(uuid4()),
    "portfolio_id": str(uuid4()),
    "asset_id": str(uuid4()),
    "asset_type": "crypto",
    "status": "open",
    "remaining_quantity": 0.04,
    "validated_at": "2026-01-01T00:00:00+00:00",
    "idempotency_key": "BTCUSDT:buy:test",
}


@pytest.fixture(autouse=True)
def isolated_file(tmp_path, monkeypatch):
    """Redirect FALLBACK_FILE to a temp path so tests don't touch real data/."""
    test_file = tmp_path / "pending_trades.jsonl"
    import agents.orchestrator.pending_trades as pt_module

    monkeypatch.setattr(pt_module, "FALLBACK_FILE", test_file)
    return test_file


@pytest.mark.asyncio
async def test_pending_trades_write_creates_jsonl(isolated_file):
    """Supabase failure → write_pending creates JSONL line with correct payload."""
    with patch("agents.orchestrator.pending_trades.log"):
        await write_pending(VALID_PAYLOAD)

    assert isolated_file.exists()
    lines = isolated_file.read_text().strip().split("\n")
    assert len(lines) == 1

    record = json.loads(lines[0])
    assert record["symbol"] == "BTCUSDT"
    assert record["shariah_check_id"] == VALID_PAYLOAD["shariah_check_id"]
    assert record["technical_report_id"] == VALID_PAYLOAD["technical_report_id"]
    assert record["sentiment_report_id"] == VALID_PAYLOAD["sentiment_report_id"]
    assert "pending_at" in record


@pytest.mark.asyncio
async def test_write_pending_serializes_decimal_payload(isolated_file):
    """Regression: Decimal values must not crash json.dumps.

    Before the fix, workflow passed model_dump() (python mode, keeps Decimal)
    and json.dumps raised TypeError, so the audit record was silently lost.
    """
    payload = {
        **VALID_PAYLOAD,
        "entry_price": Decimal("50000.12345678"),
        "quantity": Decimal("0.04"),
    }

    with patch("agents.orchestrator.pending_trades.log"):
        await write_pending(payload)

    record = json.loads(isolated_file.read_text().strip().split("\n")[0])
    assert record["entry_price"] == "50000.12345678"


@pytest.mark.asyncio
async def test_no_replay_function_exists():
    """replay_pending was removed: the fallback file is audit-only."""
    import agents.orchestrator.pending_trades as pt_module

    assert not hasattr(pt_module, "replay_pending")
    assert not hasattr(pt_module, "clear_record")


def test_get_pending_count(isolated_file):
    isolated_file.write_text(json.dumps(VALID_PAYLOAD) + "\n")
    assert get_pending_count() == 1


def test_validate_pending_file_ok(isolated_file):
    isolated_file.write_text(json.dumps(VALID_PAYLOAD) + "\n")
    is_valid, message = validate_pending_file()
    assert is_valid, message
