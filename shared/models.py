"""Pydantic models for MATS shared contracts.

Defines the data models shared between agents for consistent
message passing and API contracts. All 15 entity models match
data-model.md exactly.

Uses Pydantic v2 with Literal types for enum validation,
Decimal for financial amounts, UUID for id fields,
and timezone-aware datetime.
"""

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal, Self
from uuid import UUID

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------
class AssetType(StrEnum):
    """Supported asset categories."""

    CRYPTO = "crypto"
    US_STOCK = "us_stock"
    GULF_STOCK = "gulf_stock"


class DataSource(StrEnum):
    """Data source providers for market data."""

    BINANCE = "binance"
    YFINANCE = "yfinance"
    MARKETAUX = "marketaux"  # PRIMARY for Gulf stocks
    SAHMK = "sahmk"  # FALLBACK for Gulf stocks


# ---------------------------------------------------------------------------
# Asset
# ---------------------------------------------------------------------------
class Asset(BaseModel):
    """Tradeable financial instrument with Shariah status."""

    id: UUID | None = None
    symbol: str
    name: str
    asset_type: Literal["crypto", "us_stock", "gulf_stock"]
    exchange: str | None = None
    shariah_status: Literal["halal", "haram", "unclassified"] = "unclassified"
    shariah_last_checked: datetime | None = None
    is_active: bool = True
    data_source: Literal["binance", "yfinance", "marketaux", "sahmk"] | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


# ---------------------------------------------------------------------------
# Portfolio
# ---------------------------------------------------------------------------
class Portfolio(BaseModel):
    """Virtual paper trading portfolio."""

    id: UUID | None = None
    name: str = "default"
    initial_capital: Decimal = Field(gt=0)
    current_balance: Decimal = Field(ge=0)
    total_equity: Decimal = Field(ge=0)
    daily_pnl: Decimal = Decimal("0")
    total_pnl: Decimal = Decimal("0")
    is_trading_halted: bool = False
    halt_reason: str | None = None
    is_trading_paused: bool = False
    pause_reason: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


# ---------------------------------------------------------------------------
# Trade
# ---------------------------------------------------------------------------
class Trade(BaseModel):
    """Paper trade execution record."""

    id: UUID | None = None
    portfolio_id: UUID
    asset_id: UUID
    symbol: str
    asset_type: str | None = None
    direction: Literal["buy", "sell"]
    status: Literal["open", "closed", "cancelled"]
    entry_price: Decimal = Field(..., gt=0, description="Entry price must be positive")
    exit_price: Decimal | None = None
    quantity: Decimal = Field(..., gt=0, description="Trade quantity must be positive")
    stop_loss: Decimal = Field(
        ..., gt=0, description="Stop-loss price must be positive"
    )  # Mandatory per Constitution Principle VI
    take_profit: Decimal | None = None
    pnl: Decimal | None = None
    pnl_pct: Decimal | None = None
    technical_report_id: UUID | None = None
    sentiment_report_id: UUID | None = None
    shariah_check_id: UUID | None = None
    decision_score: Decimal | None = None
    decision_rationale: str | None = None
    close_reason: str | None = None
    is_manual: bool | None = None
    operator_rationale: str | None = None
    version: int | None = None
    risk_assessment_id: UUID | None = None
    smart_exit_triggered: bool = False
    smart_exit_signal_id: UUID | None = None
    remaining_quantity: Decimal | None = None
    original_quantity: Decimal | None = None
    realized_pnl: Decimal | None = None
    tp1_price: Decimal | None = None
    tp1_hit: bool | None = None
    tp1_hit_at: datetime | None = None
    tp1_closed_qty: Decimal | None = None
    tp2_price: Decimal | None = None
    tp2_hit: bool | None = None
    tp2_hit_at: datetime | None = None
    tp2_closed_qty: Decimal | None = None
    trailing_stop_active: bool | None = None
    trailing_stop_price: Decimal | None = None
    trailing_stop_updated_at: datetime | None = None
    btc_trend_at_entry: str | None = None
    btc_ema9_at_entry: Decimal | None = None
    btc_ema21_at_entry: Decimal | None = None
    funding_rate_at_entry: Decimal | None = None
    mtf_4h_direction: str | None = None
    mtf_4h_confidence: Decimal | None = None
    mtf_1h_direction: str | None = None
    mtf_1h_confidence: Decimal | None = None
    mtf_15m_direction: str | None = None
    mtf_15m_confidence: Decimal | None = None
    mtf_alignment_score: Decimal | None = None
    opened_at: datetime | None = None
    closed_at: datetime | None = None


# ---------------------------------------------------------------------------
# RiskAssessment
# ---------------------------------------------------------------------------
class RiskAssessment(BaseModel):
    """Pre-trade risk assessment persisted by the risk management agent."""

    id: UUID | None = None
    symbol: str
    asset_type: Literal["crypto", "us_stock", "gulf_stock", "stock"] | None = None
    direction: Literal["buy", "sell"]
    confidence_score: Decimal | None = None
    current_price: Decimal | None = None
    atr: Decimal | None = None
    atr_pct: Decimal | None = None
    volatility_class: Literal["low", "medium", "high", "extreme"] | None = None
    position_size_pct: Decimal | None = None
    recommended_capital: Decimal | None = None
    current_exposure_pct: Decimal | None = None
    portfolio_heat_pct: Decimal | None = None
    portfolio_heat_level: Literal["cool", "warm", "hot", "critical"] | None = None
    win_rate_last_10: Decimal | None = None
    open_positions_count: int | None = None
    stop_loss: Decimal | None = None
    take_profit: Decimal | None = None
    sl_method: str | None = None
    tp_method: str | None = None
    risk_reward_ratio: Decimal | None = None
    risk_score: Decimal | None = None
    approved: bool = True
    rejection_reason: str | None = None
    technical_report_id: UUID | None = None
    sentiment_report_id: UUID | None = None
    created_at: datetime | None = None


# ---------------------------------------------------------------------------
# TradeCooldown
# ---------------------------------------------------------------------------
class TradeCooldown(BaseModel):
    """Cooldown record preventing immediate re-entry on a symbol."""

    symbol: str
    trade_id: UUID | None = None
    closed_at: datetime | None = None
    cooldown_until: datetime | None = None
    cooldown_reason: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


# ---------------------------------------------------------------------------
# SmartExitSignal
# ---------------------------------------------------------------------------
class SmartExitSignal(BaseModel):
    """Smart exit analysis persisted for profitable open trades."""

    id: UUID | None = None
    trade_id: UUID
    symbol: str
    recommendation: Literal["hold", "reduce", "exit_now"]
    signal_score: int
    triggered_exit: bool = False
    technical_report_id: UUID | None = None
    sentiment_report_id: UUID | None = None
    details: dict[str, Any] | None = None
    created_at: datetime | None = None


# ---------------------------------------------------------------------------
# TechnicalReport
# ---------------------------------------------------------------------------
class TechnicalReport(BaseModel):
    """Output of the Technical Analysis agent."""

    id: UUID | None = None
    symbol: str
    asset_type: str
    timeframes: list[str]
    rsi: Decimal | None = None
    macd_value: Decimal | None = None
    macd_signal: Decimal | None = None
    macd_histogram: Decimal | None = None
    bollinger_upper: Decimal | None = None
    bollinger_middle: Decimal | None = None
    bollinger_lower: Decimal | None = None
    ema_9: Decimal | None = None
    ema_21: Decimal | None = None
    ema_50: Decimal | None = None
    ema_200: Decimal | None = None
    atr: Decimal | None = None
    adx: Decimal | None = None
    stochastic_rsi: Decimal | None = None
    volume_trend: str | None = None
    patterns_detected: list[str] | None = None
    fibonacci_levels: dict[str, Decimal] | None = None
    support_levels: list[Decimal] | None = None
    resistance_levels: list[Decimal] | None = None
    ai_summary: str | None = None
    direction: Literal["bullish", "bearish", "neutral"] | None = None
    confidence: Decimal | None = Field(default=None, ge=0, le=100)
    pattern_score: Decimal | None = None
    pattern_summary: str | None = None
    current_price: Decimal | None = None
    price_target_bullish: Decimal | None = None
    price_target_bearish: Decimal | None = None
    trend_strength: str | None = None
    created_at: datetime | None = None


# ---------------------------------------------------------------------------
# NewsItem
# ---------------------------------------------------------------------------
class NewsItem(BaseModel):
    """Individual news article collected by the News agent."""

    id: UUID | None = None
    source: str
    source_tier: int = Field(ge=1, le=3)
    title: str
    url: str | None = None
    content_summary: str | None = None
    symbols_mentioned: list[str] | None = None
    published_at: datetime | None = None
    collected_at: datetime | None = None
    relevance_score: Decimal | None = Field(default=None, ge=0, le=100)
    credibility_score: Decimal | None = Field(default=None, ge=0, le=100)


# ---------------------------------------------------------------------------
# SentimentReport
# ---------------------------------------------------------------------------
class SentimentReport(BaseModel):
    """Output of the News & Sentiment agent."""

    id: UUID | None = None
    symbol: str
    news_count: int = 0
    news_item_ids: list[UUID] | None = None
    avg_credibility: Decimal | None = None
    sentiment: Literal["very_bullish", "bullish", "neutral", "bearish", "very_bearish"]
    sentiment_score: Decimal | None = Field(default=None, ge=-100, le=100)
    key_events: list[str] | None = None
    ai_summary: str | None = None
    confidence: Decimal | None = Field(default=None, ge=0, le=100)
    created_at: datetime | None = None


# ---------------------------------------------------------------------------
# ShariahClassification
# ---------------------------------------------------------------------------
class ShariahClassification(BaseModel):
    """Shariah compliance classification record."""

    id: UUID | None = None
    asset_id: UUID
    symbol: str
    status: Literal["halal", "haram", "unclassified"]
    classification_method: (
        Literal[
            "static_list",
            "financial_filter",
            "ai_classified",
            "data_unavailable",
            "default",
            "manual",
        ]
        | None
    ) = None
    confidence: Decimal | None = None
    reason: str
    shariah_source: str | None = None
    financial_ratios: dict[str, Decimal] | None = None
    classified_by: str = "system"
    created_at: datetime | None = None


# ---------------------------------------------------------------------------
# AgentStatus
# ---------------------------------------------------------------------------
class AgentStatus(BaseModel):
    """Current health state of an agent — one row per agent (UPSERT pattern)."""

    id: UUID | None = None
    agent_name: str
    agent_port: int
    status: Literal["running", "stopped", "degraded"]
    last_health_check: datetime | None = None
    response_time_ms: int | None = None
    error_message: str | None = None
    uptime_pct: Decimal | None = None
    consecutive_failures: int = 0
    updated_at: datetime | None = None


# ---------------------------------------------------------------------------
# AgentStatusHistory
# ---------------------------------------------------------------------------
class AgentStatusHistory(BaseModel):
    """Historical log of agent status transitions only (not every health check)."""

    id: UUID | None = None
    agent_name: str
    previous_status: Literal["running", "stopped", "degraded"] | None = None
    new_status: Literal["running", "stopped", "degraded"]
    error_message: str | None = None
    changed_at: datetime | None = None


# ---------------------------------------------------------------------------
# SystemAlert
# ---------------------------------------------------------------------------
class SystemAlert(BaseModel):
    """System-wide alert with severity, category, and Telegram tracking."""

    id: UUID | None = None
    severity: Literal["critical", "error", "warning", "info"]
    category: Literal[
        "agent_down",
        "circuit_breaker",
        "trade",
        "trade_execution",
        "trade_filter",
        "broker_execution",
        "broker_mismatch",
        "portfolio_reconciliation_drift",
        "trading_pause",
        "smart_exit",
        "cooldown",
        "risk_management",
        "system",
    ]
    title: str
    message: str
    agent_name: str | None = None
    is_read: bool = False
    telegram_sent: bool = False
    created_at: datetime | None = None


# ---------------------------------------------------------------------------
# Watchlist
# ---------------------------------------------------------------------------
class Watchlist(BaseModel):
    """User's monitored assets for automated scanning."""

    id: UUID | None = None
    asset_id: UUID
    symbol: str
    priority: int = 0
    scan_interval_minutes: int = 15
    last_scanned_at: datetime | None = None
    is_active: bool = True
    added_at: datetime | None = None


# ---------------------------------------------------------------------------
# OHLCVCache
# ---------------------------------------------------------------------------
class OHLCVCache(BaseModel):
    """Cached candlestick market data."""

    id: UUID | None = None
    symbol: str
    timeframe: str
    open_time: datetime
    open: Decimal = Field(..., gt=0, description="Open price must be positive")
    high: Decimal = Field(..., gt=0, description="High price must be positive")
    low: Decimal = Field(..., gt=0, description="Low price must be positive")
    close: Decimal = Field(..., gt=0, description="Close price must be positive")
    volume: Decimal = Field(..., ge=0, description="Volume must be non-negative")
    fetched_at: datetime | None = None

    @model_validator(mode="after")
    def _high_gte_low(self) -> "OHLCVCache":
        """Validate that high >= low (defect S5)."""
        if self.high < self.low:
            raise ValueError(
                f"OHLCVCache.high ({self.high}) must be >= low ({self.low})"
            )
        return self


# ---------------------------------------------------------------------------
# PerformanceMetrics
# ---------------------------------------------------------------------------
class PerformanceMetrics(BaseModel):
    """Aggregated trading performance snapshots."""

    id: UUID | None = None
    portfolio_id: UUID
    period: Literal["daily", "weekly", "monthly"]
    period_start: datetime
    total_trades: int = 0
    winning_trades: int = 0
    losing_trades: int = 0
    win_rate: Decimal | None = None
    total_pnl: Decimal | None = None
    sharpe_ratio: Decimal | None = None
    max_drawdown: Decimal | None = None
    avg_trade_duration_hours: Decimal | None = None
    created_at: datetime | None = None


# ---------------------------------------------------------------------------
# AIResponseCache
# ---------------------------------------------------------------------------
class AIResponseCache(BaseModel):
    """Supabase-backed Gemma response cache with 1-hour TTL."""

    id: UUID | None = None
    cache_key: str
    response_json: dict[str, Any] | list[Any] | str
    created_at: datetime | None = None
    expires_at: datetime


# ---------------------------------------------------------------------------
# AppLog
# ---------------------------------------------------------------------------
class AppLog(BaseModel):
    """General operational log entry from any agent."""

    id: UUID | None = None
    agent_name: str
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
    message: str
    context: dict[str, Any] = Field(default_factory=dict)
    error_type: str | None = None
    stack_trace: str | None = None
    created_at: datetime | None = None


# ---------------------------------------------------------------------------
# Orchestrator Domain Models (In-Memory, Not Persisted)
# ---------------------------------------------------------------------------


class TradingDecision(BaseModel):
    """Result of the full workflow execution for a single asset.

    Returned by POST /analyze/{symbol} and included in ScanResult.
    """

    symbol: str
    asset_type: str
    action: Literal["BUY", "SELL", "HOLD", "REJECTED", "SKIPPED"]
    rejection_reason: str | None = None
    shariah_status: str | None = None
    shariah_confidence: Decimal | None = None
    technical_direction: str | None = None
    technical_confidence: Decimal | None = None
    technical_report_id: UUID | None = None
    sentiment_direction: str | None = None
    sentiment_confidence: Decimal | None = None
    sentiment_report_id: UUID | None = None
    combined_score: Decimal | None = None
    risk_check_passed: bool = False
    risk_rejection_reason: str | None = None
    trade_executed: bool = False
    trade_id: UUID | None = None
    risk_assessment_id: UUID | None = None
    stop_loss_price: Decimal | None = None
    take_profit_price: Decimal | None = None
    position_size_usd: Decimal | None = None
    decision_rationale: str | None = None
    mtf_alignment_score: Decimal | None = None
    mtf_overall_direction: str | None = None
    mtf_trade_allowed: bool | None = None
    mtf_rejection_reason: str | None = None
    mtf_reports: dict[str, Any] | None = None
    btc_trend_direction: str | None = None
    btc_trend_confidence: Decimal | None = None
    funding_rate: Decimal | None = None
    funding_assessment: str | None = None
    workflow_duration_seconds: float = 0.0


class RiskCheckResult(BaseModel):
    """Result of running all risk management checks.

    Returned by RiskManager.run_all_checks() to support trading decision.
    """

    position_size_ok: bool = False
    concurrent_positions_ok: bool = False
    daily_loss_ok: bool = False
    rejection_reason: str | None = None
    position_size_usd: Decimal | None = None
    stop_loss_price: Decimal | None = None
    take_profit_price: Decimal | None = None


class ScanResult(BaseModel):
    """Summary of a full watchlist scan cycle.

    Returned by POST /scan and manual scan trigger.
    """

    scan_started_at: datetime
    scan_completed_at: datetime | None = None
    assets_scanned: int = 0
    trades_executed: int = 0
    trades_rejected: int = 0
    agent_failures: int = 0
    circuit_breaker_active: bool = False
    decisions: list[TradingDecision] = Field(default_factory=list)


class PendingTrade(BaseModel):
    """Payload for pending trades JSONL fallback file.

    Written when Supabase INSERT fails; replayed on next startup.
    """

    portfolio_id: UUID
    asset_id: UUID
    symbol: str
    asset_type: str | None = None
    direction: Literal["buy", "sell"]
    entry_price: Decimal = Field(..., gt=0, description="Entry price must be positive")
    quantity: Decimal = Field(..., gt=0, description="Trade quantity must be positive")
    stop_loss: Decimal = Field(
        ..., gt=0, description="Stop-loss price must be positive"
    )
    take_profit: Decimal | None = None
    technical_report_id: UUID | None = None
    sentiment_report_id: UUID | None = None
    shariah_check_id: UUID | None = None
    risk_assessment_id: UUID | None = None
    decision_score: Decimal | None = None
    decision_rationale: str | None = None
    remaining_quantity: Decimal | None = None
    original_quantity: Decimal | None = None
    realized_pnl: Decimal | None = None
    tp1_price: Decimal | None = None
    tp2_price: Decimal | None = None
    tp1_hit: bool | None = None
    tp2_hit: bool | None = None
    trailing_stop_active: bool | None = None
    btc_trend_at_entry: str | None = None
    btc_ema9_at_entry: Decimal | None = None
    btc_ema21_at_entry: Decimal | None = None
    funding_rate_at_entry: Decimal | None = None
    mtf_4h_direction: str | None = None
    mtf_4h_confidence: Decimal | None = None
    mtf_1h_direction: str | None = None
    mtf_1h_confidence: Decimal | None = None
    mtf_15m_direction: str | None = None
    mtf_15m_confidence: Decimal | None = None
    mtf_alignment_score: Decimal | None = None
    validated_at: datetime  # Timestamp for replay tracking
    idempotency_key: str | None = None  # Phase 2: prevents duplicate on replay


class ManualTradeRequest(BaseModel):
    """Request payload for POST /trades/manual (FR-033).

    Allows operators to open trades manually, optionally bypassing
    Shariah check and signal agreement with operator_override=True.
    Risk management checks (position size, concurrent positions, circuit breaker)
    are ALWAYS enforced regardless of override.
    """

    symbol: str
    direction: Literal["buy", "sell"]
    asset_type: Literal["crypto", "us_stock", "gulf_stock"] = "crypto"
    entry_price: Decimal = Field(gt=0)
    stop_loss: Decimal = Field(gt=0)  # Mandatory per Constitution Principle VI
    take_profit: Decimal | None = None
    quantity: Decimal | None = None  # Calculated from position size if not provided
    operator_override: bool = False  # If True, bypass Shariah + signal checks
    rationale: str | None = None  # Required explanation for manual trades


class CloseTradeRequest(BaseModel):
    """Request payload for POST /trades/{id}/close (Fix #9).

    Allows closing an open trade with optional exit price override.
    If exit_price is null, current market price is used.
    """

    exit_price: Decimal | None = None
    close_reason: str = "manual_close"
    is_manual: bool = True
    operator_rationale: str = "Closed by user via dashboard"
    smart_exit_signal_id: UUID | None = None
    partial_quantity: Decimal | None = Field(default=None, gt=0)


class ShariahResult(BaseModel):
    """Result returned by Shariah Agent check endpoint."""

    status: Literal["halal", "haram", "unclassified"]
    confidence: Decimal | None = None


class TradeModifyRequest(BaseModel):
    """Request payload for PATCH /trades/{id}/modify.

    Accepts the new API field names while remaining backward-compatible
    with the existing dashboard payload keys.
    """

    model_config = ConfigDict(populate_by_name=True)

    new_stop_loss: Decimal | None = Field(
        default=None,
        validation_alias=AliasChoices("new_stop_loss", "stop_loss"),
    )
    new_take_profit: Decimal | None = Field(
        default=None,
        validation_alias=AliasChoices("new_take_profit", "take_profit"),
    )
    expected_version: int = Field(
        validation_alias=AliasChoices("expected_version", "version"),
        ge=1,
    )
    rationale: str = Field(
        validation_alias=AliasChoices("rationale", "operator_rationale")
    )

    @field_validator("new_stop_loss", "new_take_profit")
    @classmethod
    def validate_risk_param_value(cls, value: Decimal | None) -> Decimal | None:
        """Ensure provided risk-parameter updates stay finite and positive.

        SESSION 16 / F14-1: rejects zero, negative and non-finite values
        (NaN / Infinity) before any write path is reached.
        """
        if value is not None:
            if not value.is_finite():
                raise ValueError(
                    "new_stop_loss/new_take_profit must be a finite number"
                )
            if value <= 0:
                raise ValueError(
                    "new_stop_loss/new_take_profit must be > 0 if provided"
                )
        return value

    @field_validator("rationale")
    @classmethod
    def validate_rationale(cls, value: str) -> str:
        """Require a meaningful modification rationale."""
        stripped = value.strip()
        if len(stripped) < 10:
            raise ValueError("rationale must be at least 10 characters long")
        return stripped

    @model_validator(mode="after")
    def validate_requested_fields(self) -> Self:
        """Require at least one field to be changed."""
        if self.new_stop_loss is None and self.new_take_profit is None:
            raise ValueError(
                "At least one of new_stop_loss or new_take_profit must be provided"
            )
        return self

    @property
    def operator_rationale(self) -> str:
        """Backward-compatible accessor for legacy callers."""
        return self.rationale


class TradePriceUpdate(BaseModel):
    """Live price snapshot for a single open trade.

    Returned by GET /trades/prices. All Decimal math is done
    server-side; values are serialised to float for the JSON response.
    """

    trade_id: str
    symbol: str
    current_price: float | None = None
    entry_price: float
    stop_loss: float
    take_profit: float
    unrealized_pnl: float | None = None
    unrealized_pnl_pct: float | None = None
    distance_to_sl_pct: float | None = None
    distance_to_tp_pct: float | None = None
    price_direction: Literal["up", "down"] | None = None
    last_updated: str  # ISO 8601 UTC
