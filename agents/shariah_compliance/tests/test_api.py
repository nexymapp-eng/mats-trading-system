"""Integration tests for Shariah Compliance Agent API Endpoints."""

from __future__ import annotations

import time
from decimal import Decimal
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from agents.shariah_compliance.main import ClassificationResult, app
from shared.auth import verify_api_key


@pytest.fixture
def client() -> TestClient:
    """Provide TestClient with mocked API key authentication."""
    app.dependency_overrides[verify_api_key] = lambda: "test-api-key"
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def unauth_client() -> TestClient:
    """Provide TestClient without auth overrides to test authentication requirements."""
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


# ---------------------------------------------------------------------------
# NS2: Authentication Tests
# ---------------------------------------------------------------------------


def test_unauthenticated_requests_return_401(unauth_client: TestClient) -> None:
    """Sensitive endpoints must reject unauthenticated requests with HTTP 401."""
    # GET /check/{symbol}
    resp = unauth_client.get("/check/AAPL")
    assert resp.status_code == 401

    # GET /compliance/{symbol}
    resp = unauth_client.get("/compliance/AAPL")
    assert resp.status_code == 401

    # POST /classify
    resp = unauth_client.post("/classify", json={"symbols": ["AAPL"]})
    assert resp.status_code == 401

    # GET /halal-list
    resp = unauth_client.get("/halal-list")
    assert resp.status_code == 401

    # GET /haram-list
    resp = unauth_client.get("/haram-list")
    assert resp.status_code == 401


def test_health_check_unauthenticated(unauth_client: TestClient) -> None:
    """Health check endpoint should remain accessible without authentication."""
    resp = unauth_client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "healthy"
    assert data["agent"] == "shariah_compliance"


# ---------------------------------------------------------------------------
# T023: GET /check/{symbol} and /compliance/{symbol}
# ---------------------------------------------------------------------------


@patch("agents.shariah_compliance.classifier.ClassificationPipeline")
def test_get_check_symbol(mock_pipeline_class: Any, client: TestClient) -> None:
    """T023: GET /check/{symbol} returns expected classification format."""
    mock_instance = mock_pipeline_class.return_value
    mock_instance.classify_asset.return_value = ClassificationResult(
        symbol="AAPL",
        status="halal",
        confidence=Decimal("92.5"),
        classification_method="financial_filter",
        reason="Passed all screening",
        shariah_source="AAOIFI Standard 21",
    )

    response = client.get("/check/AAPL")
    assert response.status_code == 200
    data = response.json()
    assert data["success"] is True
    assert data["data"]["symbol"] == "AAPL"
    assert data["data"]["status"] == "halal"
    assert data["data"]["classification_method"] == "financial_filter"


@patch("agents.shariah_compliance.classifier.ClassificationPipeline")
def test_get_compliance_symbol_alias(
    mock_pipeline_class: Any, client: TestClient
) -> None:
    """GET /compliance/{symbol} alias behaves identically to /check/{symbol}."""
    mock_instance = mock_pipeline_class.return_value
    mock_instance.classify_asset.return_value = ClassificationResult(
        symbol="MSFT",
        status="halal",
        confidence=Decimal("88.0"),
        classification_method="ai_classified",
        reason="Compliant business",
        shariah_source="AI Evaluation",
    )

    response = client.get("/compliance/MSFT")
    assert response.status_code == 200
    data = response.json()
    assert data["success"] is True
    assert data["data"]["symbol"] == "MSFT"
    assert data["data"]["status"] == "halal"


# ---------------------------------------------------------------------------
# POST /classify — Batch Classification
# ---------------------------------------------------------------------------


@patch("agents.shariah_compliance.classifier.ClassificationPipeline")
def test_post_classify_batch(mock_pipeline_class: Any, client: TestClient) -> None:
    """POST /classify handles batch classification properly."""
    mock_instance = mock_pipeline_class.return_value
    mock_instance.classify_asset.side_effect = lambda sym, asset_type=None: (
        ClassificationResult(
            symbol=sym,
            status="halal" if sym == "AAPL" else "haram",
            confidence=Decimal("90.0"),
            classification_method="static_list",
            reason="Test reason",
        )
    )

    response = client.post("/classify", json={"symbols": ["AAPL", "WYNN"]})
    assert response.status_code == 200
    data = response.json()
    assert len(data) == 2
    assert data[0]["symbol"] == "AAPL"
    assert data[0]["status"] == "halal"
    assert data[1]["symbol"] == "WYNN"
    assert data[1]["status"] == "haram"


# ---------------------------------------------------------------------------
# T024: GET /halal-list and /haram-list
# ---------------------------------------------------------------------------


@patch("shared.supabase_client.get_supabase_client")
def test_get_halal_list(
    mock_supabase: Any, sample_assets: list[dict[str, Any]], client: TestClient
) -> None:
    """T024: GET /halal-list returns list of halal assets."""
    mock_client = mock_supabase.return_value
    mock_client.table.return_value.select.return_value.eq.return_value.execute.return_value.data = [
        a for a in sample_assets if a["symbol"] == "AAPL"
    ]

    response = client.get("/halal-list")
    assert response.status_code == 200
    data = response.json()
    assert len(data) == 1
    assert data[0]["symbol"] == "AAPL"


@patch("shared.supabase_client.get_supabase_client")
def test_get_haram_list(
    mock_supabase: Any, sample_assets: list[dict[str, Any]], client: TestClient
) -> None:
    """GET /haram-list returns list of haram assets."""
    mock_client = mock_supabase.return_value
    mock_client.table.return_value.select.return_value.eq.return_value.execute.return_value.data = [
        a for a in sample_assets if a["symbol"] == "WYNN"
    ]

    response = client.get("/haram-list")
    assert response.status_code == 200
    data = response.json()
    assert len(data) == 1
    assert data[0]["symbol"] == "WYNN"


# ---------------------------------------------------------------------------
# T025 & T026: Timing Requirements (SC-002, SC-003)
# ---------------------------------------------------------------------------


@patch("agents.shariah_compliance.classifier.ClassificationPipeline")
def test_performance_sc_002_classify(
    mock_pipeline_class: Any, client: TestClient
) -> None:
    """T025: SC-002 check_sector completes < 50ms (simulated)."""
    mock_instance = mock_pipeline_class.return_value
    mock_instance.classify_asset.return_value = ClassificationResult(
        symbol="AAPL",
        status="halal",
        confidence=Decimal("92.5"),
        classification_method="financial_filter",
        reason="Passed all screening",
        shariah_source="AAOIFI Standard 21",
    )
    start_time = time.perf_counter()
    client.get("/check/AAPL")
    end_time = time.perf_counter()

    elapsed_ms = (end_time - start_time) * 1000
    assert elapsed_ms < 50


@patch("shared.supabase_client.get_supabase_client")
def test_performance_sc_003_get_lists(mock_supabase: Any, client: TestClient) -> None:
    """T026: SC-003 get_lists completes < 100ms."""
    mock_client = mock_supabase.return_value
    mock_client.table.return_value.select.return_value.eq.return_value.execute.return_value.data = []

    start_time = time.perf_counter()
    client.get("/halal-list")
    end_time = time.perf_counter()

    elapsed_ms = (end_time - start_time) * 1000
    assert elapsed_ms < 100
