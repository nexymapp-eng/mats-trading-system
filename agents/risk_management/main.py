"""Risk Management Agent — Port 8005."""

from __future__ import annotations

import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from fastapi import Depends, FastAPI, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, field_validator

from agents.risk_management.cooldown_tracker import (
    check_symbol_cooldown,
    register_trade_cooldown,
)
from agents.risk_management.correlation_checker import (
    check_correlation_with_open_positions,
)
from agents.risk_management.dynamic_sizer import calculate_dynamic_position_size
from agents.risk_management.dynamic_sl_tp import calculate_dynamic_sl_tp
from agents.risk_management.portfolio_heat import (
    calculate_portfolio_heat,
    get_portfolio_balance,
)
from agents.risk_management.smart_exit import check_all_open_trades, evaluate_smart_exit
from shared.auth import verify_api_key
from shared.config import RISK_PORT
from shared.logger import log as db_log
from shared.risk_constants import (
    MIN_RISK_REWARD_RATIO,
    RISK_AGENT_PORT,
    RISK_SCORE_CONFIDENCE_PENALTY_MULT,
    RISK_SCORE_HEAT_PENALTY_MULT,
    RISK_SCORE_RR_BONUS_MULT,
    RISK_SCORE_VOLATILITY_PENALTY_MULT,
)
from shared.supabase_client import get_supabase_client
from shared.utils import safe_decimal

AGENT_NAME = "risk_management"
AGENT_PORT = RISK_PORT or RISK_AGENT_PORT
AGENT_VERSION = "1.0.0"
_start_time: float = 0.0
_scheduler: AsyncIOScheduler | None = None


class AssessRequest(BaseModel):
    symbol: str
    asset_type: str = "crypto"
    direction: str = "buy"
    confidence_score: Decimal = Field(ge=0, le=100)
    technical_report: dict[str, Any]
    sentiment_report: dict[str, Any]
    market_regime: str = "TRENDING"

    @field_validator("direction")
    @classmethod
    def _direction_must_be_known(cls, v: str) -> str:
        normalized = v.strip().lower()
        if normalized not in ("buy", "sell"):
            raise ValueError(f"direction must be 'buy' or 'sell', got {v!r}")
        return normalized


class CooldownRegisterRequest(BaseModel):
    symbol: str
    trade_id: str
    closed_at: datetime


class SmartExitCheckRequest(BaseModel):
    trade_id: str
    symbol: str
    direction: str
    entry_price: Decimal
    current_price: Decimal
    stop_loss: Decimal
    take_profit: Decimal | None = None
    pnl_pct: Decimal
    technical_report: dict[str, Any]
    sentiment_report: dict[str, Any]
    dispatch_close: bool = True


def _scheduler_state() -> dict[str, str]:
    if _scheduler is None:
        return {"smart_exit_scan": "stopped", "heartbeat": "stopped"}

    job = _scheduler.get_job("smart_exit_scan")
    hb_job = _scheduler.get_job("heartbeat")
    return {
        "smart_exit_scan": "running" if job and job.next_run_time else "stopped",
        "heartbeat": "running" if hb_job and hb_job.next_run_time else "stopped",
    }


def _calculate_risk_score(
    confidence_score: Decimal,
    atr_pct: Decimal,
    heat_pct: Decimal,
    risk_reward_ratio: Decimal,
) -> Decimal:
    confidence_penalty = (
        max(Decimal("0"), Decimal("100") - confidence_score)
        * RISK_SCORE_CONFIDENCE_PENALTY_MULT
    )
    volatility_penalty = atr_pct * RISK_SCORE_VOLATILITY_PENALTY_MULT
    heat_penalty = heat_pct * RISK_SCORE_HEAT_PENALTY_MULT
    rr_bonus = (
        max(Decimal("0"), risk_reward_ratio - MIN_RISK_REWARD_RATIO)
        * RISK_SCORE_RR_BONUS_MULT
    )
    score = confidence_penalty + volatility_penalty + heat_penalty - rr_bonus
    return max(Decimal("0"), min(Decimal("100"), score))


def _as_float(value: Any) -> float | None:
    if value is None:
        return None
    decimal_value = safe_decimal(value, default=Decimal("0"))
    return float(decimal_value)


def _upsert_agent_status(status: str) -> None:
    try:
        client = get_supabase_client()
        client.table("agent_status").upsert(
            {
                "agent_name": AGENT_NAME,
                "agent_port": AGENT_PORT,
                "status": status,
                "last_health_check": datetime.now(tz=UTC).isoformat(),
                "response_time_ms": 0,
                "error_message": None,
                "consecutive_failures": 0,
            },
            on_conflict="agent_name",
        ).execute()
    except Exception:
        pass


def _heartbeat_job() -> None:
    """Recurring heartbeat to update agent_status table."""
    _upsert_agent_status("running")
    # We don't log every heartbeat to avoid log bloat, but maybe once an hour?
    pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Start background smart-exit scans and register agent status."""
    del app
    global _start_time, _scheduler
    _start_time = time.time()
    _upsert_agent_status("running")

    _scheduler = AsyncIOScheduler()
    # Job 1: Smart Exit Scan — every 60 seconds
    _scheduler.add_job(
        check_all_open_trades,
        IntervalTrigger(seconds=60),
        id="smart_exit_scan",
        name="Smart Exit Scan",
        replace_existing=True,
        misfire_grace_time=60,
    )

    # Job 2: Heartbeat — every 30 seconds
    _scheduler.add_job(
        _heartbeat_job,
        IntervalTrigger(seconds=30),
        id="heartbeat",
        name="Heartbeat",
        replace_existing=True,
    )

    _scheduler.start()
    db_log("info", AGENT_NAME, "Risk management agent started", port=AGENT_PORT)

    yield

    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
    _upsert_agent_status("stopped")


app = FastAPI(
    title="MATS Risk Management Agent",
    version=AGENT_VERSION,
    description="Dynamic sizing, cooldown control, portfolio heat, and smart exits.",
    lifespan=lifespan,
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


@app.get("/health")
async def health_check() -> dict[str, Any]:
    """Return agent health and scheduler state."""
    return {
        "status": "running",
        "agent": AGENT_NAME,
        "port": AGENT_PORT,
        "version": AGENT_VERSION,
        "uptime_seconds": round(time.time() - _start_time, 1),
        "timestamp": datetime.now(tz=UTC).isoformat(),
        "scheduler_jobs": _scheduler_state(),
    }


@app.post("/assess")
async def assess_trade(
    body: AssessRequest,
    api_key_id: str = Depends(verify_api_key),
) -> dict[str, Any]:
    """Run a complete pre-trade risk assessment."""
    symbol = body.symbol.upper()
    technical_report = body.technical_report or {}
    entry_price = safe_decimal(technical_report.get("current_price"))
    atr = safe_decimal(technical_report.get("atr"))
    support_levels = technical_report.get("support_levels") or []
    resistance_levels = technical_report.get("resistance_levels") or []

    if entry_price <= 0:
        raise HTTPException(
            status_code=422, detail="technical_report.current_price is required"
        )
    if atr <= 0:
        raise HTTPException(
            status_code=422, detail="technical_report.atr must be positive"
        )

    # 1. Check Cooldown/Open Trades
    cooldown_info = check_symbol_cooldown(symbol)

    # 2. Portfolio & Heat Metrics — fail CLOSED on any computation error.
    #    A database outage must never degrade into balance=0 -> heat=0 ->
    #    "cool" -> approval. The rejection is returned as HTTP 200 so the
    #    orchestrator treats it as an explicit reject instead of falling
    #    back to its own local defaults (which happens on HTTP errors).
    try:
        portfolio_balance = get_portfolio_balance()
        heat_info = calculate_portfolio_heat(portfolio_balance)
    except Exception as exc:
        db_log(
            "error",
            AGENT_NAME,
            f"[ASSESS] {symbol} REJECTED — heat computation failed: {exc}",
        )
        return jsonable_encoder(
            {
                "risk_assessment_id": None,
                "approved": False,
                "recommended_capital": None,
                "position_size_pct": None,
                "stop_loss": None,
                "take_profit": None,
                "portfolio_heat_level": "critical",
                "portfolio_heat_pct": None,
                "risk_score": 100.0,
                "rejection_reason": f"portfolio_heat_unavailable: {exc} — failing closed",
            }
        )

    size_info = calculate_dynamic_position_size(
        symbol=symbol,
        confidence_score=body.confidence_score,
        atr=atr,
        current_price=entry_price,
        portfolio_balance=portfolio_balance,
        open_positions_count=int(heat_info["open_positions_count"]),
        market_regime=body.market_regime,
        # Pass the heat already computed above so the sizer does not query
        # portfolio heat a second time per assessment (6.6).
        portfolio_heat=heat_info,
    )
    recommended_capital = safe_decimal(size_info["recommended_capital"])
    original_quantity = (
        recommended_capital / entry_price
        if entry_price > 0 and recommended_capital > 0
        else Decimal("0")
    )
    sl_tp_info = calculate_dynamic_sl_tp(
        direction=body.direction,
        entry_price=entry_price,
        atr=atr,
        support_levels=support_levels,
        resistance_levels=resistance_levels,
        confidence_score=body.confidence_score,
        volatility_class=str(size_info["volatility_class"]),
        original_quantity=original_quantity,
    )

    heat_pct = safe_decimal(heat_info["heat_pct"])
    risk_reward_ratio = safe_decimal(sl_tp_info["risk_reward_ratio"])

    # 3. Decision Logic
    approved = True
    rejection_reason: str | None = None

    if cooldown_info["is_blocked"]:
        approved = False
        rejection_reason = cooldown_info["reason"]
    elif heat_info["heat_level"] == "critical":
        approved = False
        rejection_reason = (
            f"portfolio_heat_critical: {heat_pct.quantize(Decimal('0.01'))}% exposed"
        )
    elif risk_reward_ratio < Decimal(str(MIN_RISK_REWARD_RATIO)):
        approved = False
        rejection_reason = (
            f"risk_reward_below_minimum: {risk_reward_ratio.quantize(Decimal('0.01'))}"
        )

    risk_score = _calculate_risk_score(
        confidence_score=body.confidence_score,
        atr_pct=safe_decimal(size_info["atr_pct"]),
        heat_pct=heat_pct,
        risk_reward_ratio=risk_reward_ratio,
    )

    record = {
        "symbol": symbol,
        "asset_type": body.asset_type,
        "direction": body.direction.lower(),
        "confidence_score": float(body.confidence_score),
        "current_price": float(entry_price),
        "atr": float(atr),
        "atr_pct": _as_float(size_info["atr_pct"]),
        "volatility_class": size_info["volatility_class"],
        "position_size_pct": _as_float(size_info["position_size_pct"]),
        "recommended_capital": _as_float(size_info["recommended_capital"]),
        "current_exposure_pct": _as_float(size_info["current_exposure_pct"]),
        "portfolio_heat_pct": _as_float(heat_pct),
        "portfolio_heat_level": heat_info["heat_level"],
        "win_rate_last_10": _as_float(size_info["win_rate_last_10"]),
        "open_positions_count": int(heat_info["open_positions_count"]),
        "stop_loss": _as_float(sl_tp_info["stop_loss"]),
        "take_profit": _as_float(sl_tp_info["take_profit"]),
        "sl_method": sl_tp_info["sl_method"],
        "tp_method": sl_tp_info["tp_method"],
        "risk_reward_ratio": _as_float(risk_reward_ratio),
        "risk_score": _as_float(risk_score),
        "approved": approved,
        "rejection_reason": rejection_reason,
        "technical_report_id": technical_report.get("id"),
        "sentiment_report_id": body.sentiment_report.get("id"),
    }

    client = get_supabase_client()
    insert_result = client.table("risk_assessments").insert(record).execute()
    risk_assessment_id = insert_result.data[0]["id"]

    response = {
        "risk_assessment_id": risk_assessment_id,
        "approved": approved,
        "recommended_capital": record["recommended_capital"],
        "position_size_pct": record["position_size_pct"],
        "stop_loss": record["stop_loss"],
        "take_profit": record["take_profit"],
        "tp1": _as_float(sl_tp_info["tp1"]),
        "tp2": _as_float(sl_tp_info["tp2"]),
        "tp3": _as_float(sl_tp_info["tp3"]),
        "tp1_price": _as_float(sl_tp_info["tp1_price"]),
        "tp2_price": _as_float(sl_tp_info["tp2_price"]),
        "tp1_close_qty": _as_float(sl_tp_info["tp1_close_qty"]),
        "tp2_close_qty": _as_float(sl_tp_info["tp2_close_qty"]),
        "sl_method": record["sl_method"],
        "tp_method": record["tp_method"],
        "risk_reward_ratio": record["risk_reward_ratio"],
        "risk_score": record["risk_score"],
        "volatility_class": record["volatility_class"],
        "portfolio_heat_level": record["portfolio_heat_level"],
        "portfolio_heat_pct": record["portfolio_heat_pct"],
        "rejection_reason": rejection_reason,
    }
    return jsonable_encoder(response)


@app.get("/cooldown/check/{symbol:path}")
async def cooldown_check(
    symbol: str,
    api_key_id: str = Depends(verify_api_key),
) -> dict[str, Any]:
    """Return whether a symbol is blocked by cooldown or an open trade."""
    return check_symbol_cooldown(symbol)


@app.get("/correlation/check/{symbol:path}")
async def correlation_check(
    symbol: str,
    asset_type: str = "crypto",
    api_key_id: str = Depends(verify_api_key),
) -> dict[str, Any]:
    """Return whether a symbol is highly correlated with existing open positions."""
    return check_correlation_with_open_positions(symbol, asset_type)


@app.post("/cooldown/register")
async def cooldown_register(
    body: CooldownRegisterRequest,
    api_key_id: str = Depends(verify_api_key),
) -> dict[str, Any]:
    """Register a post-trade cooldown window."""
    db_log("info", AGENT_NAME, f"Received cooldown registration for {body.symbol}")
    return register_trade_cooldown(
        symbol=body.symbol,
        trade_id=body.trade_id,
        closed_at=body.closed_at.astimezone(UTC),
    )


@app.post("/smart-exit/check")
async def smart_exit_check(
    body: SmartExitCheckRequest,
    api_key_id: str = Depends(verify_api_key),
) -> dict[str, Any]:
    """Run a smart-exit analysis for a single trade."""
    return await evaluate_smart_exit(
        body.model_dump(mode="json"),
        dispatch_close=body.dispatch_close,
    )


@app.get("/portfolio/heat")
async def portfolio_heat(
    api_key_id: str = Depends(verify_api_key),
) -> dict[str, Any]:
    """Return current portfolio exposure metrics."""
    data = calculate_portfolio_heat()
    return jsonable_encoder(
        {
            "heat_pct": float(safe_decimal(data["heat_pct"])),
            "heat_level": data["heat_level"],
            "max_potential_loss": float(safe_decimal(data["max_potential_loss"])),
            "open_positions_count": int(data["open_positions_count"]),
        }
    )


@app.get("/assessments/recent")
async def recent_assessments(
    api_key_id: str = Depends(verify_api_key),
) -> list[dict[str, Any]]:
    """Return the most recent 20 risk assessments."""
    client = get_supabase_client()
    result = (
        client.table("risk_assessments")
        .select("*")
        .order("created_at", desc=True)
        .limit(20)
        .execute()
    )
    return jsonable_encoder(result.data or [])


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "agents.risk_management.main:app",
        host="127.0.0.1",
        port=AGENT_PORT,
        reload=True,
    )
