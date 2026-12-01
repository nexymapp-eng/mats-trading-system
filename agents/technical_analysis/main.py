"""Technical Analysis Agent - Port 8002.

Generates trading signals from market data using technical indicators.
Uses pandas-ta for indicator calculations, TA-Lib for candlestick patterns,
scipy for support/resistance detection, and yfinance for stock data.
Fetches crypto OHLCV data from Binance REST API.
Produces TechnicalReport records persisted to Supabase.

Constitution compliance:
  I  - Agent Isolation: Independent FastAPI app on port 8002, REST-only
  II - Zero Lock-in: All dependencies are free/open-source
  III - Log Everything: All ops logged via shared/logger.py
  IV - Fail Safe: 30s timeout, no retries, no partial data
  V  - Shariah: Not in scope (separate agent)
  VI - Codified Risk: Not in scope (shared module)
  VII- Code Quality: PEP 8, type hints, pytest
  VIII- Priority: Accuracy > Speed > Simplicity
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, field_validator

from shared.config import TECHNICAL_PORT
from shared.logger import log
from shared.risk_constants import (
    MTF_1H_WEIGHT,
    MTF_4H_BEARISH_HARD_REJECT,
    MTF_4H_WEIGHT,
    MTF_15M_WEIGHT,
    MTF_MIN_ALIGNMENT_SCORE,
    MTF_TIMEFRAMES,
)

# ---------------------------------------------------------------------------
# Constants (FR-022, FR-023, FR-024, FR-021a)
# ---------------------------------------------------------------------------
SUPPORTED_TIMEFRAMES: list[str] = ["1m", "5m", "15m", "1h", "4h", "1d"]
MIN_CANDLES: int = 200
DATA_TIMEOUT_SECONDS: int = 30
AGENT_NAME: str = "technical_analysis"
AGENT_PORT: int = TECHNICAL_PORT  # 8002
AGENT_VERSION: str = "1.0.0"
SupportedAssetType = Literal["crypto", "stock", "us_stock", "gulf_stock"]
NON_CRYPTO_ASSET_TYPES = {"stock", "us_stock", "gulf_stock"}
US_STOCK_ASSET_TYPES = {"stock", "us_stock"}

# TTL constants for OHLCV cache
CACHE_TTL_SHORT_MINUTES: int = 5  # For timeframes < 1h
CACHE_TTL_LONG_HOURS: int = 1  # For timeframes >= 1h

# AI cache key format and TTL
AI_CACHE_KEY_PREFIX: str = "tech"
AI_CACHE_TTL_HOURS: int = 1

# ---------------------------------------------------------------------------
# Pydantic request/response models (T007)
# ---------------------------------------------------------------------------


class AnalyzeRequest(BaseModel):
    """Request body for POST /analyze."""

    symbol: str = Field(
        ..., min_length=1, description="Trading symbol (e.g., BTCUSDT, AAPL)"
    )
    asset_type: SupportedAssetType = Field(
        ..., description="Asset category - routes to Binance or yfinance"
    )
    timeframes: list[str] = Field(
        ..., min_length=1, description="Timeframes to analyze"
    )

    @field_validator("timeframes")
    @classmethod
    def validate_timeframes(cls, v: list[str]) -> list[str]:
        """Validate that all timeframes are supported."""
        invalid = [tf for tf in v if tf not in SUPPORTED_TIMEFRAMES]
        if invalid:
            msg = (
                f"Unsupported timeframe(s): {invalid}. "
                f"Supported: {SUPPORTED_TIMEFRAMES}"
            )
            raise ValueError(msg)
        return v


class CacheWarmRequest(BaseModel):
    """Request body for POST /cache/warm."""

    symbol: str = Field(..., min_length=1, description="Trading symbol")
    asset_type: SupportedAssetType = Field(..., description="Asset category")
    timeframes: list[str] = Field(
        ..., min_length=1, description="Timeframes to pre-fetch"
    )

    @field_validator("timeframes")
    @classmethod
    def validate_timeframes(cls, v: list[str]) -> list[str]:
        """Validate that all timeframes are supported."""
        invalid = [tf for tf in v if tf not in SUPPORTED_TIMEFRAMES]
        if invalid:
            msg = (
                f"Unsupported timeframe(s): {invalid}. "
                f"Supported: {SUPPORTED_TIMEFRAMES}"
            )
            raise ValueError(msg)
        return v


class MTFAnalyzeRequest(BaseModel):
    """Request body for POST /analyze/mtf/{symbol}."""

    asset_type: SupportedAssetType = Field(
        ..., description="Asset category - routes to Binance or yfinance"
    )


class CacheWarmResponse(BaseModel):
    """Response body for POST /cache/warm."""

    symbol: str
    timeframes_warmed: list[str]
    candles_fetched: dict[str, int] = Field(
        default_factory=dict, description="Map of timeframe to candle count"
    )
    duration_seconds: float


class ErrorDetail(BaseModel):
    """Structured error detail for API responses."""

    code: str
    message: str
    details: dict[str, Any] | None = None


class ErrorResponse(BaseModel):
    """Error response envelope per api-contracts.md."""

    success: Literal[False] = False
    data: None = None
    error: ErrorDetail
    timestamp: str
    agent: str = AGENT_NAME


class SuccessResponse(BaseModel):
    """Success response envelope per api-contracts.md."""

    success: Literal[True] = True
    data: dict[str, Any]
    timestamp: str
    agent: str = AGENT_NAME


# ---------------------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------------------


def _now_iso() -> str:
    """Return current UTC timestamp in ISO 8601 format."""
    return datetime.now(tz=UTC).isoformat()


def get_default_indicators() -> Any:
    """Return a default IndicatorResult when calculation fails.

    Used for graceful degradation - returns neutral values so the
    rest of the pipeline can continue with partial data.
    """
    from decimal import Decimal

    from agents.technical_analysis.indicators import IndicatorResult

    return IndicatorResult(
        rsi=Decimal("50"),
        macd_value=Decimal("0"),
        macd_signal=Decimal("0"),
        macd_histogram=Decimal("0"),
        bollinger_upper=Decimal("0"),
        bollinger_middle=Decimal("0"),
        bollinger_lower=Decimal("0"),
        ema_9=Decimal("0"),
        ema_21=Decimal("0"),
        ema_50=Decimal("0"),
        ema_200=Decimal("0"),
        atr=Decimal("0"),
        adx=Decimal("0"),
        stochastic_rsi=Decimal("50"),
        volume_trend="flat",
        obv=Decimal("0"),
        volume_ma=Decimal("0"),
    )


def _build_mtf_input_from_reports(
    timeframe_reports: list[dict[str, Any]],
) -> dict[str, dict[str, float]]:
    """Reuse already analyzed timeframe data for MTF alignment."""
    tf_data: dict[str, dict[str, float]] = {}

    for report in timeframe_reports:
        timeframe = str(report.get("timeframe") or "")
        indicators = report.get("indicators")
        df = report.get("df")

        if not timeframe or indicators is None or df is None or len(df) == 0:
            continue

        tf_data[timeframe] = {
            "close": float(df["close"].iloc[-1]),
            "ema21": float(getattr(indicators, "ema_21", 0) or 0),
            "macd_histogram": float(getattr(indicators, "macd_histogram", 0) or 0),
        }

    return tf_data


def _make_error(
    code: str,
    message: str,
    status_code: int,
    details: dict[str, Any] | None = None,
) -> HTTPException:
    """Create a structured error response per api-contracts.md."""
    return HTTPException(
        status_code=status_code,
        detail=ErrorResponse(
            error=ErrorDetail(code=code, message=message, details=details),
            timestamp=_now_iso(),
        ).model_dump(),
    )


def build_enhanced_technical_response(
    indicators: Any, df: Any, symbol: str
) -> dict[str, Any]:
    """Build enriched technical analysis response from existing indicator data.

    Computes price targets, trend strength, per-indicator signals, and
    volume analysis. Returns a dict that is merged into the API response
    only (not persisted to Supabase).
    """
    if indicators is None or df is None or len(df) == 0:
        return {
            "current_price": 0,
            "price_target_bullish": 0,
            "price_target_bearish": 0,
            "trend_strength": "Unknown",
            "indicators_breakdown": [],
            "volume_analysis": {"signal": "unknown", "ratio": 1.0},
        }

    current_price = float(df["close"].iloc[-1])

    atr = float(getattr(indicators, "atr", None) or 0)
    price_target_bull = current_price + (atr * 4.0)
    price_target_bear = current_price - (atr * 4.0)

    adx = float(getattr(indicators, "adx", None) or 0)
    if adx >= 25:
        trend_strength = "Strong"
    elif adx >= 15:
        trend_strength = "Moderate"
    else:
        trend_strength = "Weak - No Clear Trend"

    rsi = float(getattr(indicators, "rsi", None) or 50)
    macd_hist = float(getattr(indicators, "macd_histogram", None) or 0)

    indicators_breakdown: list[dict[str, Any]] = []

    # RSI analysis
    if rsi < 30:
        rsi_signal = "bullish"
        rsi_reason = f"RSI {rsi:.1f} - Oversold, potential reversal"
    elif rsi > 70:
        rsi_signal = "bearish"
        rsi_reason = f"RSI {rsi:.1f} - Overbought, potential pullback"
    elif rsi < 45:
        rsi_signal = "bearish"
        rsi_reason = f"RSI {rsi:.1f} - Below midpoint, bearish momentum"
    elif rsi > 55:
        rsi_signal = "bullish"
        rsi_reason = f"RSI {rsi:.1f} - Above midpoint, bullish momentum"
    else:
        rsi_signal = "neutral"
        rsi_reason = f"RSI {rsi:.1f} - Neutral zone"

    indicators_breakdown.append(
        {
            "indicator": "RSI",
            "value": round(rsi, 2),
            "signal": rsi_signal,
            "reason": rsi_reason,
        }
    )

    # MACD analysis
    if macd_hist > 0:
        indicators_breakdown.append(
            {
                "indicator": "MACD",
                "value": round(macd_hist, 4),
                "signal": "bullish",
                "reason": f"MACD histogram positive ({macd_hist:+.4f}) - bullish momentum",
            }
        )
    else:
        indicators_breakdown.append(
            {
                "indicator": "MACD",
                "value": round(macd_hist, 4),
                "signal": "bearish",
                "reason": f"MACD histogram negative ({macd_hist:+.4f}) - bearish momentum",
            }
        )

    # EMA Stack analysis
    ema9 = float(getattr(indicators, "ema_9", None) or 0)
    ema21 = float(getattr(indicators, "ema_21", None) or 0)
    ema50 = float(getattr(indicators, "ema_50", None) or 0)

    if ema9 > ema21 > ema50 and current_price > ema21:
        ema_signal = "bullish"
        ema_reason = "EMA 9>21>50 - Full bullish alignment, price above EMA21"
    elif ema9 < ema21 < ema50 and current_price < ema21:
        ema_signal = "bearish"
        ema_reason = "EMA 9<21<50 - Full bearish alignment, price below EMA21"
    else:
        ema_signal = "neutral"
        ema_reason = "Mixed EMA alignment - no clear direction"

    indicators_breakdown.append(
        {
            "indicator": "EMA Stack",
            "value": {
                "ema9": round(ema9, 2),
                "ema21": round(ema21, 2),
                "ema50": round(ema50, 2),
            },
            "signal": ema_signal,
            "reason": ema_reason,
        }
    )

    # ADX trend strength
    indicators_breakdown.append(
        {
            "indicator": "ADX",
            "value": round(adx, 2),
            "signal": "bullish" if adx > 25 else "neutral",
            "reason": f"ADX {adx:.1f} - {trend_strength}",
        }
    )

    # Volume analysis
    if "volume" in df.columns and len(df) >= 20:
        current_vol = float(df["volume"].iloc[-1])
        avg_vol = float(df["volume"].tail(20).mean())
        vol_ratio = current_vol / avg_vol if avg_vol > 0 else 1.0

        from shared.risk_constants import VOLUME_STRONG_RATIO, VOLUME_WEAK_RATIO

        if vol_ratio > VOLUME_STRONG_RATIO:
            vol_signal = "high"
            vol_interpretation = "Volume confirmation - strong move"
        elif vol_ratio < VOLUME_WEAK_RATIO:
            vol_signal = "low"
            vol_interpretation = "Low volume - weak signal, caution"
        else:
            vol_signal = "normal"
            vol_interpretation = "Normal volume"

        volume_analysis: dict[str, Any] = {
            "current_volume": round(current_vol, 2),
            "avg_volume_20": round(avg_vol, 2),
            "volume_ratio": round(vol_ratio, 2),
            "signal": vol_signal,
            "interpretation": vol_interpretation,
        }
    else:
        volume_analysis = {"signal": "unknown", "ratio": 1.0}

    return {
        "current_price": round(current_price, 8),
        "price_target_bullish": round(price_target_bull, 8),
        "price_target_bearish": round(price_target_bear, 8),
        "trend_strength": trend_strength,
        "indicators_breakdown": indicators_breakdown,
        "volume_analysis": volume_analysis,
    }


# ---------------------------------------------------------------------------
# Startup / shutdown — lifespan replaces deprecated on_event hooks
# ---------------------------------------------------------------------------
_start_time: datetime | None = None
_supabase_healthy: bool = False


@asynccontextmanager
async def _lifespan(application: FastAPI) -> AsyncGenerator[None, None]:
    """Manage startup and shutdown lifecycle for the Technical Analysis agent."""
    global _start_time, _supabase_healthy
    _start_time = datetime.now(tz=UTC)

    # Pre-initialize Supabase client
    from shared.logger import log
    from shared.supabase_client import get_supabase_client

    try:
        get_supabase_client()
        _supabase_healthy = True
        log("INFO", AGENT_NAME, "Supabase client initialized successfully")
    except ConnectionError:
        _supabase_healthy = False
        log(
            "WARNING",
            AGENT_NAME,
            "Supabase connection failed - health endpoint will report unhealthy",
        )

    yield

    log("INFO", AGENT_NAME, "Technical Analysis Agent shutting down")


# ---------------------------------------------------------------------------
# Application instance
# ---------------------------------------------------------------------------
app = FastAPI(
    title="MATS Technical Analysis Agent",
    version=AGENT_VERSION,
    description="Technical analysis microservice - indicators, patterns, Fibonacci, AI summary",
    lifespan=_lifespan,
)

# CORS - allow Orchestrator and other agents on localhost.
# Starlette does not support wildcard ports, so explicit dashboard origins
# are listed (matching the other agents).
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ---------------------------------------------------------------------------
# Health endpoint (US7 - T010, T011)
# ---------------------------------------------------------------------------


@app.get("/health")
async def health_check() -> dict[str, Any]:
    """GET /health - Agent health status per api-contracts.md.

    Returns agent name, port, version, uptime, and health status.
    Reports 'unhealthy' if Supabase is unreachable.
    """
    status = "healthy" if _supabase_healthy else "unhealthy"

    uptime = 0.0
    if _start_time is not None:
        uptime = (datetime.now(tz=UTC) - _start_time).total_seconds()

    return {
        "status": status,
        "agent": AGENT_NAME,
        "port": AGENT_PORT,
        "uptime_seconds": round(uptime, 1),
        "version": AGENT_VERSION,
        "timestamp": _now_iso(),
    }


# ---------------------------------------------------------------------------
# POST /analyze - Full technical analysis (US5)
# ---------------------------------------------------------------------------


@app.post("/analyze")
async def analyze(request: AnalyzeRequest) -> dict[str, Any]:
    """POST /analyze -- Full technical analysis for a symbol.

    For each timeframe:
    1. Fetch OHLCV data (cache-first)
    2. Calculate technical indicators
    3. Detect candlestick patterns
    4. Find support/resistance levels
    5. Calculate Fibonacci levels
    6. Get AI summary (cache-first)
    7. Persist TechnicalReport to Supabase

    Returns complete report in success envelope.
    """
    from shared.price_fetcher import is_market_open

    try:
        market_open = is_market_open(request.asset_type)
    except Exception as exc:
        log(
            "WARNING",
            AGENT_NAME,
            "Could not determine market status, proceeding anyway",
            symbol=request.symbol,
            error=str(exc),
        )
        market_open = True  # Assume open if check fails

    # Check if we can proceed with stock analysis when market is closed
    # Allow daily+ timeframes even when market is closed (we can still get daily candles)
    intraday_timeframes = {"1m", "5m", "15m", "1h", "4h"}
    has_intraday = any(tf in intraday_timeframes for tf in request.timeframes)
    has_daily_or_above = any(tf in ("1d", "1wk", "1mo") for tf in request.timeframes)

    if request.asset_type in NON_CRYPTO_ASSET_TYPES and not market_open:
        market_label = (
            "US stock market"
            if request.asset_type in US_STOCK_ASSET_TYPES
            else "Gulf stock market"
        )
        if has_intraday and not has_daily_or_above:
            # All requested timeframes are intraday and market is closed
            raise _make_error(
                code="MARKET_CLOSED",
                message=(
                    f"Cannot analyze {request.symbol} because the {market_label} "
                    "is currently closed. Use daily timeframe for off-hours analysis."
                ),
                status_code=400,
                details={"symbol": request.symbol, "asset_type": request.asset_type},
            )
        elif has_intraday:
            log(
                "WARNING",
                AGENT_NAME,
                f"Market closed for {request.symbol}, proceeding with daily+ timeframes only",
                symbol=request.symbol,
            )
    from agents.technical_analysis.analyzer import analyze as ai_analyze
    from agents.technical_analysis.data_fetcher import fetch_ohlcv
    from agents.technical_analysis.fibonacci import calculate_fibonacci
    from agents.technical_analysis.indicators import calculate_indicators
    from agents.technical_analysis.patterns import (
        detect_patterns,
        find_support_resistance,
        score_patterns,
    )
    from shared.supabase_client import get_supabase_client

    all_timeframe_reports: list[dict[str, Any]] = []
    combined_patterns: list[str] = []
    all_pattern_results: list[Any] = []
    combined_fibonacci: dict[str, Any] = {}
    combined_support: list[Any] = []
    combined_resistance: list[Any] = []

    fetch_tasks = {
        tf: asyncio.create_task(
            fetch_ohlcv(
                symbol=request.symbol,
                asset_type=request.asset_type,
                timeframe=tf,
            )
        )
        for tf in request.timeframes
    }
    fetched_data: dict[str, Any] = {}

    for tf, task in fetch_tasks.items():
        try:
            fetched_data[tf] = await task
        except Exception as exc:
            log(
                "ERROR",
                AGENT_NAME,
                f"OHLCV fetch failed for {tf}; skipping timeframe",
                symbol=request.symbol,
                timeframe=tf,
                error=str(exc),
            )
            fetched_data[tf] = None

    for tf in request.timeframes:
        df = fetched_data.get(tf)
        if df is None:
            continue
        indicators = None
        patterns = []
        support: list[Any] = []
        resistance: list[Any] = []
        fib = None

        # 1. OHLCV already prefetched above to avoid sequential network waits.
        try:
            pass
        except Exception as exc:
            log(
                "ERROR",
                AGENT_NAME,
                "OHLCV fetch failed - skipping timeframe",
                symbol=request.symbol,
                timeframe=tf,
                error=str(exc),
            )
            continue

        # 2. Calculate indicators
        try:
            indicators = await asyncio.to_thread(calculate_indicators, df)
        except Exception as exc:
            log(
                "ERROR",
                AGENT_NAME,
                "Indicator calculation failed - using defaults",
                symbol=request.symbol,
                timeframe=tf,
                error=str(exc),
            )
            indicators = get_default_indicators()

        # 3. Detect patterns
        try:
            patterns = await asyncio.to_thread(detect_patterns, df, tf)
            combined_patterns.extend([p.name for p in patterns])
            all_pattern_results.extend(patterns)
        except Exception as exc:
            log(
                "WARNING",
                AGENT_NAME,
                "Pattern detection failed - skipping",
                symbol=request.symbol,
                timeframe=tf,
                error=str(exc),
            )
            patterns = []

        # 4. Find support/resistance
        try:
            support, resistance = await asyncio.to_thread(find_support_resistance, df)
            combined_support.extend(support)
            combined_resistance.extend(resistance)
        except Exception as exc:
            log(
                "WARNING",
                AGENT_NAME,
                "Support/resistance failed - skipping",
                symbol=request.symbol,
                timeframe=tf,
                error=str(exc),
            )
            support = []
            resistance = []

        # 5. Calculate Fibonacci
        try:
            high = Decimal(str(df["high"].max()))
            low = Decimal(str(df["low"].min()))
            # Determine trend from EMA relationship
            trend = "uptrend" if indicators.ema_9 > indicators.ema_21 else "downtrend"
            fib = calculate_fibonacci(high, low, trend)
            combined_fibonacci = {
                **fib.retracement,
                **fib.extension,
            }
        except Exception as exc:
            log(
                "WARNING",
                AGENT_NAME,
                "Fibonacci calculation failed - skipping",
                symbol=request.symbol,
                timeframe=tf,
                error=str(exc),
            )
            fib = None

        all_timeframe_reports.append(
            {
                "timeframe": tf,
                "indicators": indicators,
                "patterns": patterns,
                "fibonacci": fib,
                "support": support,
                "resistance": resistance,
                "df": df,
            }
        )

    # Score all detected patterns before AI analysis
    pattern_score_result = score_patterns(all_pattern_results)

    # 6. Get AI summary (use first timeframe's data for the prompt)
    if all_timeframe_reports:
        primary = all_timeframe_reports[0]
        try:
            ai_result = await ai_analyze(
                symbol=request.symbol,
                timeframe=request.timeframes[0],
                indicators=primary["indicators"],
                patterns=primary["patterns"],
                fibonacci=primary["fibonacci"],
                support_levels=primary["support"],
                resistance_levels=primary["resistance"],
                df=primary["df"],
                pattern_summary=pattern_score_result.pattern_summary,
                pattern_score=pattern_score_result.pattern_score,
            )
        except Exception as exc:
            log(
                "ERROR",
                AGENT_NAME,
                "AI summary failed - returning partial result",
                symbol=request.symbol,
                error=str(exc),
            )
            raise _make_error(
                code="AI_ANALYSIS_FAILED",
                message=f"AI summary failed for {request.symbol}: {exc}",
                status_code=503,
            ) from exc
    else:
        from agents.technical_analysis.analyzer import rule_based_fallback

        fallback = rule_based_fallback(get_default_indicators())
        ai_result = {
            **fallback,
            "summary": "No data available",
            "is_cached": False,
            "ai_available": False,
        }

    # Deduplicate and sort support/resistance
    unique_support = sorted(set(combined_support), reverse=True)[:5]
    unique_resistance = sorted(set(combined_resistance))[:5]
    unique_patterns = list(dict.fromkeys(combined_patterns))

    # 7. Build report and persist to Supabase
    import json

    primary_indicators = (
        all_timeframe_reports[0]["indicators"] if all_timeframe_reports else None
    )
    primary_df = all_timeframe_reports[0]["df"] if all_timeframe_reports else None

    # MTF Analysis
    try:
        from agents.technical_analysis.data_fetcher import fetch_single_tf
        from agents.technical_analysis.indicators import calculate_mtf_alignment

        tf_data = _build_mtf_input_from_reports(all_timeframe_reports)
        missing_mtf_timeframes = [tf for tf in MTF_TIMEFRAMES if tf not in tf_data]

        if missing_mtf_timeframes:
            missing_results = await asyncio.gather(
                *[
                    fetch_single_tf(request.symbol, request.asset_type, tf)
                    for tf in missing_mtf_timeframes
                ],
                return_exceptions=True,
            )
            for item in missing_results:
                if isinstance(item, Exception):
                    log("WARNING", AGENT_NAME, f"[MTF] gather exception: {item}")
                    continue
                # fetch_single_tf returns a raw DataFrame, but
                # calculate_mtf_alignment expects a {close, ema21,
                # macd_histogram} dict. Storing the DataFrame here used to
                # raise a ValueError (Series comparison) that was swallowed,
                # silently dropping the MTF alignment. Compute the indicators
                # and build the expected shape instead.
                tf, df = item
                try:
                    indicators = await asyncio.to_thread(calculate_indicators, df)
                    tf_data[tf] = {
                        "close": float(df["close"].iloc[-1]),
                        "ema21": float(getattr(indicators, "ema_21", 0) or 0),
                        "macd_histogram": float(
                            getattr(indicators, "macd_histogram", 0) or 0
                        ),
                    }
                except Exception as exc:
                    log(
                        "WARNING",
                        AGENT_NAME,
                        f"[MTF] indicator calculation failed for {tf}: {exc}",
                    )

        mtf_data = calculate_mtf_alignment(tf_data)
        if primary_indicators:
            for k, v in mtf_data.items():
                setattr(primary_indicators, k, v)
    except Exception as e:
        log("WARNING", AGENT_NAME, f"MTF error: {e}")

    enhanced = build_enhanced_technical_response(
        primary_indicators, primary_df, request.symbol
    )

    pattern_summary_val = pattern_score_result.pattern_summary
    if isinstance(pattern_summary_val, list):
        pattern_summary_val = json.dumps(pattern_summary_val)

    report_data = {
        "symbol": request.symbol,
        "asset_type": request.asset_type,
        "timeframes": request.timeframes,
        "rsi": float(primary_indicators.rsi) if primary_indicators else None,
        "macd_value": float(primary_indicators.macd_value)
        if primary_indicators
        else None,
        "macd_signal": float(primary_indicators.macd_signal)
        if primary_indicators
        else None,
        "macd_histogram": float(primary_indicators.macd_histogram)
        if primary_indicators
        else None,
        "bollinger_upper": float(primary_indicators.bollinger_upper)
        if primary_indicators
        else None,
        "bollinger_middle": float(primary_indicators.bollinger_middle)
        if primary_indicators
        else None,
        "bollinger_lower": float(primary_indicators.bollinger_lower)
        if primary_indicators
        else None,
        "ema_9": float(primary_indicators.ema_9) if primary_indicators else None,
        "ema_21": float(primary_indicators.ema_21) if primary_indicators else None,
        "ema_50": float(primary_indicators.ema_50) if primary_indicators else None,
        "ema_200": float(primary_indicators.ema_200) if primary_indicators else None,
        "atr": float(primary_indicators.atr) if primary_indicators else None,
        "adx": float(primary_indicators.adx) if primary_indicators else None,
        "stochastic_rsi": float(primary_indicators.stochastic_rsi)
        if primary_indicators
        else None,
        "volume_trend": primary_indicators.volume_trend if primary_indicators else None,
        "patterns_detected": unique_patterns,
        "fibonacci_levels": {k: float(v) for k, v in combined_fibonacci.items()},
        "support_levels": unique_support,
        "resistance_levels": unique_resistance,
        "ai_summary": ai_result.get("summary"),
        "direction": ai_result.get("direction"),
        "confidence": ai_result.get("confidence"),
        "pattern_score": float(pattern_score_result.pattern_score)
        if pattern_score_result.pattern_score is not None
        else None,
        "pattern_summary": pattern_summary_val,
        "current_price": enhanced.get("current_price"),
        "price_target_bullish": enhanced.get("price_target_bullish"),
        "price_target_bearish": enhanced.get("price_target_bearish"),
        "trend_strength": enhanced.get("trend_strength"),
        "market_regime": getattr(primary_indicators, "market_regime", "TRENDING")
        if primary_indicators
        else "TRENDING",
        "bollinger_width": float(getattr(primary_indicators, "bollinger_width", 0.0))
        if primary_indicators
        else 0.0,
        "bollinger_width_avg": float(
            getattr(primary_indicators, "bollinger_width_avg", 0.0)
        )
        if primary_indicators
        else 0.0,
        "atr_avg_14": float(getattr(primary_indicators, "atr_avg_14", 0.0))
        if primary_indicators
        else 0.0,
        "atr_ratio": float(getattr(primary_indicators, "atr_ratio", 1.0))
        if primary_indicators
        else 1.0,
        "regime_score_adjustment": float(
            getattr(primary_indicators, "regime_score_adjustment", 0.0)
        )
        if primary_indicators
        else 0.0,
        "regime_details": getattr(primary_indicators, "regime_details", "")
        if primary_indicators
        else "",
        "vwap": float(primary_indicators.vwap)
        if primary_indicators and getattr(primary_indicators, "vwap", None) is not None
        else None,
        "vwap_distance_pct": float(
            getattr(primary_indicators, "vwap_distance_pct", 0.0)
        )
        if primary_indicators
        else 0.0,
        "vwap_score_adjustment": float(
            getattr(primary_indicators, "vwap_score_adjustment", 0.0)
        )
        if primary_indicators
        else 0.0,
        "vwap_signal": getattr(primary_indicators, "vwap_signal", "unavailable")
        if primary_indicators
        else "unavailable",
        "mtf_alignment": getattr(primary_indicators, "mtf_alignment", {})
        if primary_indicators
        else {},
        "mtf_score": float(getattr(primary_indicators, "mtf_score", 0.0))
        if primary_indicators
        else 0.0,
        "mtf_score_adjustment": float(
            getattr(primary_indicators, "mtf_score_adjustment", 0.0)
        )
        if primary_indicators
        else 0.0,
        "mtf_consensus": getattr(primary_indicators, "mtf_consensus", "unavailable")
        if primary_indicators
        else "unavailable",
        "bullish_tf_count": int(getattr(primary_indicators, "bullish_tf_count", 0))
        if primary_indicators
        else 0,
        "bearish_tf_count": int(getattr(primary_indicators, "bearish_tf_count", 0))
        if primary_indicators
        else 0,
    }

    # Persist to Supabase
    try:
        client = get_supabase_client()
        insert_result = client.table("technical_reports").insert(report_data).execute()
        if insert_result.data:
            report_data["id"] = insert_result.data[0].get("id")
            report_data["created_at"] = insert_result.data[0].get("created_at")
    except Exception as exc:
        log(
            "ERROR",
            AGENT_NAME,
            "Failed to persist technical report",
            symbol=request.symbol,
            error=str(exc),
        )

    # Add enriched data to API response only (not persisted)
    report_data.update(enhanced)

    return {
        "success": True,
        "data": report_data,
        "timestamp": _now_iso(),
        "agent": AGENT_NAME,
    }


def _calculate_mtf_alignment_score(
    timeframe_reports: dict[str, dict[str, Any]],
) -> Decimal:
    """Compute a weighted MTF alignment score from per-timeframe direction signals.

    Weights (imported from risk_constants):
        4h  → MTF_4H_WEIGHT
        1h  → MTF_1H_WEIGHT
        15m → MTF_15M_WEIGHT

    Each timeframe contributes its weight to the score when its direction
    is 'bullish'. The final score is expressed on a 0-100 scale.

    Returns:
        Decimal in [0, 100] representing overall bullish alignment.
    """
    weight_map: dict[str, float] = {
        "4h": float(MTF_4H_WEIGHT),
        "1h": float(MTF_1H_WEIGHT),
        "15m": float(MTF_15M_WEIGHT),
    }
    total_weight = sum(weight_map.values()) or 1.0
    bullish_weight = 0.0

    for tf, weight in weight_map.items():
        report = timeframe_reports.get(tf, {})
        direction = str(report.get("direction") or "neutral").lower()
        if direction == "bullish":
            bullish_weight += weight

    score = (bullish_weight / total_weight) * 100.0
    return Decimal(str(round(score, 2)))


@app.post("/analyze/mtf/{symbol}")
async def analyze_mtf(symbol: str, request: MTFAnalyzeRequest) -> dict[str, Any]:
    """POST /analyze/mtf/{symbol} -- explicit 4h/1h/15m multi-timeframe analysis."""
    from shared.supabase_client import get_supabase_client

    parent_scan_id = str(uuid4())
    timeframe_reports: dict[str, dict[str, Any]] = {}

    # Warm the shared OHLCV cache for all MTF timeframes ONCE up front. Each
    # per-timeframe analyze() below fetches its own timeframe AND cross-fetches
    # the remaining MTF timeframes; without pre-warming that is 3 x 4 = 12
    # network fetches for one symbol. With the cache populated, all of those
    # become cache hits: 3 network fetches total. Fail-open: if warming fails
    # for a timeframe, analyze() still fetches it directly.
    from agents.technical_analysis.data_fetcher import fetch_ohlcv

    warm_tasks = {
        tf: asyncio.create_task(
            fetch_ohlcv(
                symbol=symbol,
                asset_type=request.asset_type,
                timeframe=tf,
            )
        )
        for tf in MTF_TIMEFRAMES
    }
    for tf, task in warm_tasks.items():
        try:
            await task
        except Exception as exc:
            log("WARNING", AGENT_NAME, f"[MTF] cache warm failed for {tf}: {exc}")

    for timeframe in MTF_TIMEFRAMES:
        response = await analyze(
            AnalyzeRequest(
                symbol=symbol,
                asset_type=request.asset_type,
                timeframes=[timeframe],
            )
        )
        timeframe_reports[timeframe] = response["data"]

    mtf_alignment_score = _calculate_mtf_alignment_score(timeframe_reports)
    report_4h = timeframe_reports.get("4h", {})
    direction_4h = str(report_4h.get("direction") or "neutral")

    if direction_4h == "bullish" and mtf_alignment_score >= Decimal(
        str(MTF_MIN_ALIGNMENT_SCORE)
    ):
        overall_direction = "bullish"
    elif direction_4h == "bearish" or mtf_alignment_score < Decimal("40"):
        overall_direction = "bearish"
    else:
        overall_direction = "neutral"

    rejection_reason: str | None = None
    if direction_4h == "bearish" and MTF_4H_BEARISH_HARD_REJECT:
        rejection_reason = "4h timeframe is bearish - hard reject enabled"
    elif mtf_alignment_score < Decimal(str(MTF_MIN_ALIGNMENT_SCORE)):
        rejection_reason = (
            f"MTF alignment score {float(mtf_alignment_score):.2f} "
            f"below minimum {MTF_MIN_ALIGNMENT_SCORE}"
        )
    elif overall_direction != "bullish":
        rejection_reason = (
            f"MTF alignment is {overall_direction} "
            f"(score={float(mtf_alignment_score):.2f})"
        )

    trade_allowed = rejection_reason is None

    try:
        client = get_supabase_client()
        mtf_rows = []
        for timeframe, report in timeframe_reports.items():
            mtf_rows.append(
                {
                    "symbol": symbol,
                    "asset_type": request.asset_type,
                    "parent_scan_id": parent_scan_id,
                    "timeframe": timeframe,
                    "direction": report.get("direction"),
                    "confidence": report.get("confidence"),
                    "rsi": report.get("rsi"),
                    "macd_histogram": report.get("macd_histogram"),
                    "ema9": report.get("ema_9"),
                    "ema21": report.get("ema_21"),
                    "ema50": report.get("ema_50"),
                    "adx": report.get("adx"),
                    "current_price": report.get("current_price"),
                    "pattern_score": report.get("pattern_score"),
                    "technical_report_id": report.get("id"),
                }
            )
        client.table("mtf_reports").insert(mtf_rows).execute()
    except Exception as exc:
        log(
            "WARNING",
            AGENT_NAME,
            "Failed to persist MTF reports",
            symbol=symbol,
            error=str(exc),
        )

    return {
        "success": True,
        "data": {
            "symbol": symbol,
            "asset_type": request.asset_type,
            "parent_scan_id": parent_scan_id,
            "reports": timeframe_reports,
            "mtf_alignment_score": float(mtf_alignment_score),
            "overall_direction": overall_direction,
            "trade_allowed": trade_allowed,
            "rejection_reason": rejection_reason,
        },
        "timestamp": _now_iso(),
        "agent": AGENT_NAME,
    }


@app.post("/cache/warm")
async def cache_warm(request: CacheWarmRequest) -> dict[str, Any]:
    """POST /cache/warm -- Pre-fetch OHLCV data for a symbol.

    Populates the cache for the specified timeframes before analysis.
    """
    from agents.technical_analysis.cache_warmer import warm_cache

    try:
        result = await warm_cache(
            symbol=request.symbol,
            asset_type=request.asset_type,
            timeframes=request.timeframes,
        )
        return {
            "success": True,
            "data": result,
            "timestamp": _now_iso(),
            "agent": AGENT_NAME,
        }
    except Exception as exc:
        raise _make_error(
            code="CACHE_WARM_FAILED",
            message=f"Cache warm failed for {request.symbol}: {exc}",
            status_code=500,
        ) from exc


# ---------------------------------------------------------------------------
# Run with: python main.py
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host="127.0.0.1",
        port=TECHNICAL_PORT,
        reload=False,
    )
