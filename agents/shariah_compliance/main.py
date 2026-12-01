"""Shariah Compliance Agent — Port 8001.

Classifies assets as Halal/Haram/Unclassified using a three-layer pipeline:
static haram sector lists, AAOIFI financial ratio screening, and
AI-assisted classification. All decisions are persistently logged.
Unclassified assets are treated as BLOCKED (fail-safe).
"""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime

# Decimal stays a runtime import: Pydantic resolves model field annotations.
from decimal import Decimal  # noqa: TC003
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Shared module imports (Phase 1 infrastructure)
# ---------------------------------------------------------------------------
from shared import supabase_client
from shared.asset_types import resolve_asset_type
from shared.auth import verify_api_key
from shared.config import SHARIAH_PORT
from shared.logger import log

# ---------------------------------------------------------------------------
# Application metadata
# ---------------------------------------------------------------------------
AGENT_NAME = "shariah_compliance"
AGENT_PORT = SHARIAH_PORT  # 8001
AGENT_VERSION = "1.0.0"
_start_time: float = 0.0

# ---------------------------------------------------------------------------
# Pydantic Response Models (T005)
# ---------------------------------------------------------------------------


class ErrorResponse(BaseModel):
    """Structured error object inside the response envelope."""

    code: str
    message: str
    details: dict[str, Any] | None = None


class ResponseEnvelope(BaseModel):
    """Common Response Envelope for all Shariah agent responses.

    Matches the contract defined in contracts/shariah-agent-contract.md.
    """

    success: bool
    data: Any = None
    error: ErrorResponse | None = None
    timestamp: str
    agent: str = AGENT_NAME


class FinancialRatios(BaseModel):
    """AAOIFI financial ratio data returned with a classification."""

    debt_to_equity: Decimal | None = None
    interest_income_pct: Decimal | None = None
    cash_receivables_pct: Decimal | None = None


class ClassificationResult(BaseModel):
    """Single asset classification result — the core output of this agent."""

    symbol: str
    status: Literal["halal", "haram", "unclassified"]
    confidence: Decimal = Field(ge=0, le=100)
    classification_method: (
        Literal[
            "static_list",
            "financial_filter",
            "ai_classified",
            "data_unavailable",
            "default",
            "manual",
            "known_halal_bypass",
        ]
        | None
    ) = None
    reason: str
    shariah_source: str | None = None
    financial_ratios: FinancialRatios | None = None
    is_cached: bool = False
    valid_until: str | None = None
    classified_at: str | None = None


class BatchClassifyRequest(BaseModel):
    """Request body for POST /classify — batch classification."""

    symbols: list[str] = Field(min_length=1, max_length=50)
    asset_type: Literal["crypto", "stock", "us_stock", "gulf_stock"] | None = (
        None  # auto-detect if None
    )


class BatchClassifyItem(BaseModel):
    """Compact classification result used in batch responses."""

    symbol: str
    status: Literal["halal", "haram", "unclassified"]
    confidence: Decimal = Field(ge=0, le=100)
    classification_method: (
        Literal[
            "static_list",
            "financial_filter",
            "ai_classified",
            "data_unavailable",
            "default",
            "manual",
            "known_halal_bypass",
        ]
        | None
    ) = None


class BatchClassifyResponse(BaseModel):
    """Response data for POST /classify — aggregated batch results."""

    results: list[BatchClassifyItem]
    total: int
    halal_count: int
    haram_count: int
    unclassified_count: int


class AssetListEntry(BaseModel):
    """Single entry in the halal-list or haram-list response."""

    symbol: str
    confidence: Decimal = Field(ge=0, le=100)
    method: str
    last_checked: str | None = None


class AssetListResponse(BaseModel):
    """Response data for GET /halal-list and GET /haram-list."""

    assets: list[AssetListEntry]
    total: int


# ---------------------------------------------------------------------------
# FastAPI Application (T004) — lifespan replaces deprecated on_event hooks
# ---------------------------------------------------------------------------


@asynccontextmanager
async def _lifespan(application: FastAPI) -> AsyncGenerator[None, None]:
    """Manage startup and shutdown lifecycle for the Shariah Compliance agent."""
    global _start_time
    _start_time = time.time()

    # Verify shared module connectivity
    try:
        supabase_client.get_supabase_client()
        log("INFO", AGENT_NAME, "Supabase client initialized successfully")
    except Exception as exc:
        log(
            "ERROR", AGENT_NAME, "Supabase client initialization failed", error=str(exc)
        )

    log(
        "INFO",
        AGENT_NAME,
        "Shariah Compliance Agent started",
        port=AGENT_PORT,
        version=AGENT_VERSION,
    )

    yield

    log("INFO", AGENT_NAME, "Shariah Compliance Agent shutting down")


app = FastAPI(
    title="Shariah Compliance Agent",
    description="Classifies assets as Halal/Haram/Unclassified using static lists, AAOIFI financial screening, and AI analysis.",
    version=AGENT_VERSION,
    lifespan=_lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Health Endpoint (T004)
# ---------------------------------------------------------------------------


@app.get("/health")
async def health_check() -> dict[str, Any]:
    """Standard agent health check endpoint.

    Returns agent metadata, uptime, and health status.
    """
    uptime = time.time() - _start_time if _start_time else 0
    return {
        "status": "healthy",
        "agent": AGENT_NAME,
        "port": AGENT_PORT,
        "uptime_seconds": round(uptime, 1),
        "version": AGENT_VERSION,
        "timestamp": datetime.now(tz=UTC).isoformat(),
    }


# ---------------------------------------------------------------------------
# Phase 6: Shariah Agent Endpoints (Authenticated)
# ---------------------------------------------------------------------------


@app.get("/check/{symbol}")
@app.get("/compliance/{symbol}")
async def check_symbol(
    symbol: str,
    asset_type: str | None = None,
    _api_key_id: str = Depends(verify_api_key),
) -> dict[str, Any]:
    """Classify a single asset. Auto-detects asset type via canonical resolver."""
    from agents.shariah_compliance.classifier import ClassificationPipeline

    detected = resolve_asset_type(symbol, asset_type)
    pipeline = ClassificationPipeline()
    result = await asyncio.to_thread(
        pipeline.classify_asset, symbol, asset_type=detected
    )
    return ResponseEnvelope(
        success=True,
        data=result.model_dump(),
        timestamp=datetime.now(tz=UTC).isoformat(),
    ).model_dump()


@app.post("/classify", response_model=list[ClassificationResult])
async def classify_batch(
    request: BatchClassifyRequest,
    _api_key_id: str = Depends(verify_api_key),
) -> list[ClassificationResult]:
    """Classify a batch of assets. Non-blocking threadpool execution."""
    from agents.shariah_compliance.classifier import ClassificationPipeline

    pipeline = ClassificationPipeline()

    def _run_batch() -> list[ClassificationResult]:
        items: list[ClassificationResult] = []
        for sym in request.symbols:
            detected = resolve_asset_type(sym, request.asset_type)
            items.append(pipeline.classify_asset(sym, asset_type=detected))
        return items

    return await asyncio.to_thread(_run_batch)


@app.get("/halal-list", response_model=list[dict[str, Any]])
async def get_halal_list(
    _api_key_id: str = Depends(verify_api_key),
) -> list[dict[str, Any]]:
    """Retrieve all halal classified assets."""

    def _query() -> list[dict[str, Any]]:
        supabase = supabase_client.get_supabase_client()
        res = (
            supabase.table("assets").select("*").eq("shariah_status", "halal").execute()
        )
        return res.data if res.data else []

    return await asyncio.to_thread(_query)


@app.get("/haram-list", response_model=list[dict[str, Any]])
async def get_haram_list(
    _api_key_id: str = Depends(verify_api_key),
) -> list[dict[str, Any]]:
    """Retrieve all haram classified assets."""

    def _query() -> list[dict[str, Any]]:
        supabase = supabase_client.get_supabase_client()
        res = (
            supabase.table("assets").select("*").eq("shariah_status", "haram").execute()
        )
        return res.data if res.data else []

    return await asyncio.to_thread(_query)
