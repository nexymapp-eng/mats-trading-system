"""API-level tests for the risk management agent."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def client():
    with patch("agents.risk_management.main.AsyncIOScheduler") as scheduler_cls:
        scheduler = MagicMock()
        scheduler_cls.return_value = scheduler

        from agents.risk_management.main import app

        from shared.auth import verify_api_key

        app.dependency_overrides[verify_api_key] = lambda: "test-api-key"
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            yield ac
        app.dependency_overrides.clear()


async def test_health_endpoint_returns_running(client: AsyncClient) -> None:
    response = await client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "running"
    assert body["agent"] == "risk_management"


async def test_assess_endpoint_rejects_critical_portfolio_heat(
    client: AsyncClient,
) -> None:
    mock_db = MagicMock()
    mock_db.table.return_value.insert.return_value.execute.return_value = MagicMock(
        data=[{"id": "risk-123"}]
    )

    with (
        patch(
            "agents.risk_management.main.check_symbol_cooldown",
            return_value={"is_blocked": False},
        ),
        patch(
            "agents.risk_management.main.get_portfolio_balance",
            return_value=Decimal("100000"),
        ),
        patch(
            "agents.risk_management.main.calculate_portfolio_heat",
            return_value={
                "heat_pct": Decimal("65"),
                "heat_level": "critical",
                "max_potential_loss": Decimal("5000"),
                "open_positions_count": 5,
            },
        ),
        patch(
            "agents.risk_management.main.calculate_dynamic_position_size",
            return_value={
                "atr_pct": Decimal("1.0"),
                "volatility_class": "low",
                "recommended_capital": Decimal("2500"),
                "position_size_pct": Decimal("2.5"),
                "current_exposure_pct": Decimal("65"),
                "win_rate_last_10": Decimal("50"),
            },
        ),
        patch(
            "agents.risk_management.main.calculate_dynamic_sl_tp",
            return_value={
                "stop_loss": Decimal("95"),
                "take_profit": Decimal("110"),
                "tp1": Decimal("105"),
                "tp2": Decimal("108"),
                "tp3": Decimal("110"),
                "tp1_price": Decimal("105"),
                "tp2_price": Decimal("108"),
                "tp1_close_qty": Decimal("0.1"),
                "tp2_close_qty": Decimal("0.1"),
                "sl_method": "atr_based",
                "tp_method": "atr_based",
                "risk_reward_ratio": Decimal("2.0"),
            },
        ),
        patch("agents.risk_management.main.get_supabase_client", return_value=mock_db),
    ):
        response = await client.post(
            "/assess",
            json={
                "symbol": "BTCUSDT",
                "asset_type": "crypto",
                "direction": "buy",
                "confidence_score": 80,
                "technical_report": {
                    "id": "tech-1",
                    "current_price": 100,
                    "atr": 2,
                    "support_levels": [95],
                    "resistance_levels": [110],
                },
                "sentiment_report": {"id": "sent-1"},
            },
        )

    assert response.status_code == 200
    body = response.json()
    assert body["approved"] is False
    assert "portfolio_heat_critical" in body["rejection_reason"]
    assert body["risk_assessment_id"] == "risk-123"


async def test_assess_endpoint_fails_closed_when_heat_unavailable(
    client: AsyncClient,
) -> None:
    """DB outage → reject with heat=critical, returned as HTTP 200.

    HTTP 200 matters: the orchestrator falls back to its own local defaults on
    HTTP errors (fail-open), so the rejection must be an explicit payload.
    """
    with (
        patch(
            "agents.risk_management.main.check_symbol_cooldown",
            return_value={"is_blocked": False},
        ),
        patch(
            "agents.risk_management.main.get_portfolio_balance",
            side_effect=RuntimeError("connection refused"),
        ),
    ):
        response = await client.post(
            "/assess",
            json={
                "symbol": "BTCUSDT",
                "asset_type": "crypto",
                "direction": "buy",
                "confidence_score": 80,
                "technical_report": {
                    "id": "tech-1",
                    "current_price": 100,
                    "atr": 2,
                },
                "sentiment_report": {"id": "sent-1"},
            },
        )

    assert response.status_code == 200
    body = response.json()
    assert body["approved"] is False
    assert body["portfolio_heat_level"] == "critical"
    assert "portfolio_heat_unavailable" in body["rejection_reason"]


async def test_assess_endpoint_rejects_unknown_direction(client: AsyncClient) -> None:
    """An unknown direction must be a 422, never silently treated as a sell."""
    response = await client.post(
        "/assess",
        json={
            "symbol": "BTCUSDT",
            "asset_type": "crypto",
            "direction": "long",
            "confidence_score": 80,
            "technical_report": {"id": "tech-1", "current_price": 100, "atr": 2},
            "sentiment_report": {"id": "sent-1"},
        },
    )

    assert response.status_code == 422


async def test_smart_exit_endpoint_returns_exit_now(client: AsyncClient) -> None:
    with patch(
        "agents.risk_management.main.evaluate_smart_exit",
        new=AsyncMock(
            return_value={
                "trade_id": "trade-1",
                "recommendation": "exit_now",
                "signal_score": 75,
                "signal_id": "sig-1",
                "close_requested": False,
                "signals": [],
            }
        ),
    ):
        response = await client.post(
            "/smart-exit/check",
            json={
                "trade_id": "trade-1",
                "symbol": "BTCUSDT",
                "direction": "buy",
                "entry_price": 100,
                "current_price": 101,
                "stop_loss": 95,
                "take_profit": 110,
                "pnl_pct": 1.0,
                "technical_report": {"pattern_score": -0.4},
                "sentiment_report": {"sentiment": "bearish"},
                "dispatch_close": False,
            },
        )

    assert response.status_code == 200
    assert response.json()["recommendation"] == "exit_now"
