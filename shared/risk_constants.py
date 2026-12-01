"""Hard-coded risk management constants for MATS.

Implements Constitution Principle VI (Codified Risk Management).
All risk parameters are defined here - no magic numbers in agent code.

Last audit: 2026-06-30 (MATS-FIX-PLAN.md Phase 0)
Constants verified against actual deployed values — docs now match code.

Stability-fix audit (2026-07-05, MATS-STABILITY-FIX-PLAN.md P3.1):
The live values below are the intentional production calibration. They MUST
NOT be silently changed. The following constants differ from values that some
older tests still assume; those tests are pre-existing failures tracked as
constant-drift (NOT caused by the stability fixes):

  - FUNDING_RATE_EXTREME_HARD_REJECT = False
      -> test_extreme_funding_rate_blocks_crypto_trade expects True (blocks).
         Live behaviour: extreme funding is a soft signal, not a hard reject.
  - BTC_STRONG_BEARISH_HARD_REJECT = False
      -> test_weak_altcoin_is_still_blocked_during_strong_btc_downtrend expects
         a hard block; live behaviour reduces size instead of blocking.
  - MAX_OPEN_POSITIONS_CAPITAL = 10000.00
      -> test_risk_concurrent_more_than_five_allowed assumes a 30k cap; the cap
         was deliberately lowered to 10k per operator request.

Restoring the old documented values requires measured evidence (backtest or
trade-data review) and an explicit progress-report entry — see P3.1.
"""

from __future__ import annotations

import os
from decimal import Decimal

# ---------------------------------------------------------------------------
# Market hours (US stocks)
# ---------------------------------------------------------------------------
US_MARKET_OPEN_HOUR_EST: int = 9
US_MARKET_OPEN_MINUTE_EST: int = 30
US_MARKET_CLOSE_HOUR_EST: int = 16
US_MARKET_CLOSE_MINUTE_EST: int = 0

# ---------------------------------------------------------------------------
# Signal combination and thresholds
# ---------------------------------------------------------------------------
# -- Signal Weights ----------------------------------------------------------
TECHNICAL_SIGNAL_WEIGHT = Decimal("0.60")
SENTIMENT_SIGNAL_WEIGHT = Decimal("0.25")
PATTERN_SCORE_WEIGHT = Decimal("0.15")  # 15% from candlestick pattern score

# -- Thresholds ------------------------------------------------------------------
# Audit 2026-06-30: actual values below (previously documented as 65/60/40/12).
MIN_CONFIDENCE_THRESHOLD = 48  # combined score must exceed this (was 65 in old docs)
MIN_TECHNICAL_CONFIDENCE = 50  # was 60 in old docs
MIN_SENTIMENT_CONFIDENCE = 30  # was 40 in old docs
MIN_ADX_FOR_TRADE = 10  # was 12 in old docs

# -- Trend Filter (mandatory, cannot be overridden) ---------------------------
REQUIRE_EMA_ALIGNMENT = True  # EMA9 > EMA21 (> EMA50) for BUY
EMA_TOLERANCE_PCT = 0.002
BUY_RSI_MIN = 38
BUY_RSI_MAX = 82
SELL_RSI_MIN = 24
SELL_RSI_MAX = 63
SR_PROXIMITY_REJECT_PCT = 0.285

# -- Candle Pattern Check -----------------------------------------------------
REJECT_ON_COUNTER_PATTERN = True  # reject if patterns strongly oppose direction

# -- Pre-trade filter penalty cap -------------------------------------------
MAX_PRETRADE_PENALTY = 12  # cap on total pre-trade filter deductions

# -- Risk Parameters ---------------------------------------------------------
ATR_STOP_LOSS_MULTIPLIER = Decimal("2.0")
ATR_TAKE_PROFIT_MULTIPLIER = Decimal("3.0")
MIN_RISK_REWARD_RATIO = Decimal("1.5")

# -- Position Sizing ---------------------------------------------------------
MAX_POSITION_SIZE_PCT = Decimal("0.02")
# Raised from 5 → 20 as a high sanity cap. The real limit is now capital-based
# (see check_concurrent_positions in orchestrator/risk_manager.py). Trades are
# blocked by available capital (MAX_OPEN_POSITIONS_CAPITAL), not by a fixed count.
MAX_CONCURRENT_POSITIONS = 20
# Reverted to $10,000 per user request. The capital-based concurrent check
# still allows more than 5 trades if individual position sizes are small.
MAX_OPEN_POSITIONS_CAPITAL = Decimal("10000.00")
MIN_CAPITAL_TO_DEPLOY = Decimal("50.00")
# Absolute per-trade capital ceiling (was hardcoded in dynamic_sizer.py).
# Raised from $3,000 → $4,000 to let high-confidence trades (1.8x) reach 3.6%.
MAX_TRADE_CAPITAL = Decimal("4000.0")

# -- Circuit Breaker ---------------------------------------------------------
DAILY_LOSS_CIRCUIT_BREAKER_PCT = Decimal("0.10")
STOP_LOSS_MANDATORY = True
CIRCUIT_BREAKER_HALTS_SCANNING: bool = True
CIRCUIT_BREAKER_CLOSES_OPEN_POSITIONS: bool = False
CIRCUIT_BREAKER_AUTO_RESETS_NEXT_DAY: bool = True
CIRCUIT_BREAKER_RESET_HOUR_UTC: int = 0

# ---------------------------------------------------------------------------
# Agent communication (Constitution Principle IV - Fail Safe)
# NOTE: AGENT_CALL_TIMEOUT_SECONDS, AGENT_RETRY_COUNT, and
# AGENT_HEALTH_CHECK_INTERVAL_SECONDS are defined here for backward
# compatibility but the live values are read from shared.config (env-driven).
# RISK_AGENT_PORT is likewise overridden by config.RISK_PORT.
AGENT_CALL_TIMEOUT_SECONDS: int = 30
AGENT_HEALTH_CHECK_INTERVAL_SECONDS: int = 60
AGENT_RETRY_COUNT: int = 0

# ---------------------------------------------------------------------------
# Risk Management Agent
# ---------------------------------------------------------------------------
RISK_AGENT_PORT: int = 8005  # Dead — use config.RISK_PORT instead
COOLDOWN_HOURS: int = 4
MIN_PROFIT_FOR_SMART_EXIT_PCT = Decimal("0.5")

# Dynamic Sizing Limits
MIN_TRADE_CAPITAL = Decimal("200.0")
# Raised from 0.03 → 0.04 so high-confidence multiplier (1.8x) is not clamped
# at 3%: 0.02 * 1.8 = 0.036, needs >= 0.04 ceiling to take effect.
MAX_TRADE_CAPITAL_PCT = Decimal("0.04")
MAX_CAPITAL_EXPOSURE_PCT = Decimal("0.60")

# Smart Exit Thresholds
SMART_EXIT_SIGNAL_THRESHOLD: int = 60
SMART_EXIT_WARN_THRESHOLD: int = 30

# Portfolio Heat
PORTFOLIO_HEAT_CRITICAL_PCT = Decimal("60")
PORTFOLIO_HEAT_HOT_PCT = Decimal("40")

# ---------------------------------------------------------------------------
# Correlation Limits — Task B: Graduated thresholds (was flat 0.70 reject)
# ---------------------------------------------------------------------------
MAX_CORRELATION_ALLOWED = 0.70  # Legacy alias — kept for backward compat
MAX_CORRELATION_HARD_REJECT = 0.85  # ≥ 0.85 → hard reject (was 0.70)
MAX_CORRELATION_SOFT_REDUCE = 0.70  # 0.70-0.85 -> allow at reduced size
CORRELATION_SOFT_SIZE_MULTIPLIER = 0.40  # Trade at 40% size when 0.70-0.85

# ---------------------------------------------------------------------------
# Scanner Settings
# ---------------------------------------------------------------------------
# How often the watchlist scanner runs (in minutes).
# Changed from 15 → 5 on 2026-05-08 to capture faster market moves.
# ai_cache.py TTL = 1 hour so most Gemma calls are served from cache,
# keeping actual API usage well within the 4,500 req/day limit.
# Audit 2026-06-30: SCAN_INTERVAL_MINUTES=5 (was documented as 15), SCANNER_MAX_ASSETS_PER_CYCLE=8 (was 4).
SCAN_INTERVAL_MINUTES: int = 5
SCANNER_MAX_CONCURRENT_WORKFLOWS: int = 4
SCANNER_MAX_ASSETS_PER_CYCLE: int = 8  # was documented as 4 in old docs

# ---------------------------------------------------------------------------
# Market Regime, VWAP, and MTF Constants
# ---------------------------------------------------------------------------
# Market Regime
# Audit 2026-06-30: REGIME_RANGING_THRESHOLD_BONUS=2 (was documented as 8).
REGIME_RANGING_THRESHOLD_BONUS = 2  # was documented as 8 in old docs (audit 2026-06-30)
REGIME_TRENDING_SCORE_BONUS = 5.0
REGIME_RANGING_SCORE_PENALTY = -5.0
REGIME_HIGH_VOLATILITY_PENALTY = -20.0

# Cap on cumulative score penalties — prevents absurd rejections
# e.g. RANGING(-5) + VWAP(-5) + MTF(-10) would be -20 → capped at -5.0
# Audit 2026-06-30: MAX_TOTAL_SCORE_PENALTY=-5.0 (was documented as -15).
MAX_TOTAL_SCORE_PENALTY = -5.0  # was documented as -15 in old docs (audit 2026-06-30)
MIN_FINAL_SCORE_TO_LOG = 50.0  # Only log alerts if score ≥ 50

# Task E2: WEAK_TREND regime (ADX 20-25) — between RANGING and TRENDING
WEAK_TREND_SCORE_PENALTY = -4.0  # Lighter than RANGING
# Audit 2026-06-30: WEAK_TREND_EFFECTIVE_THRESHOLD=55 (was documented as 70).
WEAK_TREND_EFFECTIVE_THRESHOLD = (
    55  # was documented as 70 in old docs (audit 2026-06-30)
)
WEAK_TREND_POSITION_MULTIPLIER = 0.75  # Reduce position size to 75%

# ADX thresholds for regime detection — now explicit (Task E2)
ADX_RANGING_MAX = 20  # ADX < 20 → RANGING
ADX_WEAK_TREND_MIN = 20  # 20 ≤ ADX < 25 → WEAK_TREND (new)
ADX_WEAK_TREND_MAX = 25  # ADX ≥ 25 → TRENDING
ADX_TRENDING_MIN = 25  # unchanged

# VWAP
VWAP_ABOVE_BONUS = 5.0
VWAP_FAR_ABOVE_PENALTY = -3.0
VWAP_BELOW_PENALTY = -5.0
VWAP_FAR_THRESHOLD_PCT = 2.0

# MTF
MTF_ALL_ALIGNED_BONUS = 10.0
MTF_TWO_ALIGNED_BONUS = 5.0
MTF_ONE_ALIGNED_PENALTY = -5.0
MTF_NONE_ALIGNED_PENALTY = -10.0

# ---------------------------------------------------------------------------
# Win-rate Improvement Controls
# ---------------------------------------------------------------------------
# Multi-Timeframe Analysis (explicit orchestrator/technical workflow)
MTF_ENABLED: bool = True
# Multi-Timeframe (MTF) configuration
MTF_TIMEFRAMES: list[str] = ["4h", "1h", "15m"]
MTF_4H_WEIGHT = Decimal("0.50")
MTF_1H_WEIGHT = Decimal("0.35")
MTF_15M_WEIGHT = Decimal("0.15")
MTF_MIN_ALIGNMENT_SCORE = 40
MTF_4H_BEARISH_HARD_REJECT: bool = False

# Task E3: Minimum AI confidence gate — no trade if Gemma < 50%
MIN_AI_CONFIDENCE_THRESHOLD = 50

# Task E4: Volume signal constants
VOLUME_STRONG_RATIO = 1.5  # current_vol / avg_vol ≥ 1.5 → strong
VOLUME_WEAK_RATIO = 0.8  # current_vol / avg_vol < 0.8 → weak
VOLUME_STRONG_BONUS = 5.0  # score bonus for strong volume
VOLUME_WEAK_PENALTY = -10.0  # score penalty for weak volume (bigger = more impactful)

# BTC market filter
BTC_FILTER_ENABLED: bool = True
BTC_BEARISH_PENALTY = 3
BTC_BEARISH_THRESHOLD_BONUS = 1
# When enabled, a strong BTC downtrend blocks only weak alt setups.
# Strong setups may still pass, but with a higher score bar and smaller size.
BTC_STRONG_BEARISH_HARD_REJECT: bool = False
BTC_STRONG_BEARISH_THRESHOLD_BONUS = 1
BTC_STRONG_BEARISH_SIZE_MULTIPLIER = Decimal("0.60")
BTC_STRONG_BEARISH_OVERRIDE_MIN_TECHNICAL_CONFIDENCE = 65
BTC_STRONG_BEARISH_OVERRIDE_MIN_BULLISH_TFS = 2
BTC_FILTER_APPLIES_TO: list[str] = ["crypto"]
BTC_EXCLUDED_SYMBOLS: list[str] = ["BTCUSDT"]

# Task C: BTC Proxy (4h EMA-based, reads from ohlcv_cache)
BTC_BEARISH_THRESHOLD_OVERRIDE = 80  # Raise effective threshold when BTC bearish on 4h
BTC_BULLISH_SCORE_BONUS = 5.0  # Bonus when BTC bullish on 4h
BTC_CACHE_LOOKBACK_CANDLES = 50  # How many 4h candles to read from cache
BTC_PROXY_TIMEFRAME = "4h"  # Timeframe for BTC proxy analysis
BTC_PROXY_MIN_ADX = 20  # Min ADX to consider BTC trend valid

# Funding rate filter
FUNDING_RATE_ENABLED: bool = True
FUNDING_RATE_HIGH_THRESHOLD = Decimal("0.001")
FUNDING_RATE_EXTREME_THRESHOLD = Decimal("0.003")
FUNDING_RATE_HIGH_PENALTY = 8
FUNDING_RATE_EXTREME_HARD_REJECT: bool = False
FUNDING_RATE_CACHE_MINUTES = 30
FUNDING_RATE_NEGATIVE_BONUS = 5

# Partial profit-taking / trailing stop
PARTIAL_PROFIT_ENABLED: bool = True
TP1_RATIO = Decimal("0.50")
TP2_RATIO = Decimal("0.30")
TP1_RR_LEVEL = Decimal("1.0")
TP2_RR_LEVEL = Decimal("2.0")
TRAILING_STOP_ATR_MULTIPLIER = Decimal("1.5")

# Dead flags — position_monitor.py uses dynamic TP-based breakeven and
# trailing logic instead.  Kept for backward compat with any imports.
MOVE_SL_TO_BREAKEVEN_ON_TP1: bool = True
TRAILING_STOP_ACTIVATE_ON_TP1: bool = True

# ATR-based TP levels (Task 5A)
TP1_ATR_MULTIPLIER = Decimal("1.5")  # TP1 = entry + ATR * 1.5
# TP2 uses ATR_TAKE_PROFIT_MULTIPLIER (3.0) already defined above
TRAILING_STOP_TIGHT_ATR_MULTIPLIER = Decimal("0.7")  # tighter trail after TP2

# Exit fractions for partial exits — must match TP1_RATIO/TP2_RATIO
# so the plan (workflow) and execution (position_monitor) agree.
TP1_EXIT_FRACTION = Decimal("0.5")  # exit 50% at TP1 (matches TP1_RATIO)
TP2_EXIT_FRACTION = Decimal("0.3")  # exit 30% of remaining at TP2 (matches TP2_RATIO)

# ---------------------------------------------------------------------------
# Task G: Pending Entries (Confirmation Candle)
# ---------------------------------------------------------------------------
PENDING_ENTRY_EXPIRY_MINUTES = 120  # Pending entries expire after 2 hours
# Patterns that require waiting for a confirmation candle before entering
PATTERNS_REQUIRING_CONFIRMATION: list[str] = [
    "engulfing",
    "morning_star",
    "evening_star",
    "three_white_soldiers",
    "three_black_crows",
]

# ---------------------------------------------------------------------------
# Phase 4: Centralized agent-specific timeouts and scoring constants
# ---------------------------------------------------------------------------

# Per-agent call timeouts (seconds) — workflow.py
SENTIMENT_TIMEOUT_SECONDS = 120
TECHNICAL_TIMEOUT_SECONDS = 150
RISK_AGENT_TIMEOUT_SECONDS = 5
COOLDOWN_TIMEOUT_SECONDS = 2

# Pre-trade penalty points — workflow.py _apply_pre_trade_penalties()
PRETRADE_PENALTY_PRIMARY_TF_BEARISH = 8
PRETRADE_PENALTY_DOWNTREND_MTF_BULLISH = 5
PRETRADE_PENALTY_DOWNTREND_MTF_BEARISH = 10
PRETRADE_PENALTY_PRICE_BELOW_EMA21 = 6
PRETRADE_PENALTY_EMA9_BELOW_EMA21 = 4
PRETRADE_PENALTY_LOW_VOLUME = 5
PRETRADE_BONUS_HIGH_VOLUME = -4
PRETRADE_PENALTY_SR_PROXIMITY = 8
PRETRADE_BONUS_SENTIMENT_CONFIRMS = -5
PRETRADE_PENALTY_SENTIMENT_CONTRADICTS = 8

# Pre-trade MTF bonus (different from score-adjustment MTF bonuses above)
MTF_PRETRADE_BONUS_ALL_ALIGNED = 8
MTF_PRETRADE_BONUS_TWO_ALIGNED = 3
MTF_PRETRADE_PENALTY_ONE_ALIGNED = -5

# Pattern scoring thresholds (shared by workflow.py, analyzer.py, smart_exit.py)
PATTERN_CONFIRM_THRESHOLD = Decimal("0.3")
PATTERN_STRONG_OPPOSITION_THRESHOLD = Decimal("0.6")
PATTERN_CONFIRM_BONUS = 5
PATTERN_STRONG_OPPOSITION_PENALTY = 10

# Smart-exit scoring weights — smart_exit.py
SMART_EXIT_PATTERN_POINTS = 30
SMART_EXIT_RSI_POINTS = 20
SMART_EXIT_EMA_POINTS = 25
SMART_EXIT_SENTIMENT_POINTS = 25
SMART_EXIT_VOLUME_POINTS = 15
SMART_EXIT_SR_POINTS = 20
SMART_EXIT_RSI_OVERBOUGHT = Decimal("75")
SMART_EXIT_RSI_OVERSOLD = Decimal("25")

# Volatility-based SL multipliers — dynamic_sl_tp.py
VOLATILITY_SL_MULTIPLIER_EXTREME = Decimal("3.0")
VOLATILITY_SL_MULTIPLIER_HIGH = Decimal("2.5")
VOLATILITY_SL_MULTIPLIER_NORMAL = Decimal("2.0")
VOLATILITY_SL_MULTIPLIER_LOW = Decimal("1.5")

# Confidence-tiered thresholds (shared by dynamic_sl_tp.py & dynamic_sizer.py)
CONFIDENCE_TIER_HIGH = 85
CONFIDENCE_TIER_MEDIUM = 75
CONFIDENCE_TIER_LOW = 65

# Confidence-tiered RR ratios — dynamic_sl_tp.py
RR_RATIO_HIGH_CONFIDENCE = Decimal("3.0")
RR_RATIO_MEDIUM_CONFIDENCE = Decimal("2.5")
RR_RATIO_LOW_CONFIDENCE = Decimal("2.0")
RR_RATIO_MINIMUM = MIN_RISK_REWARD_RATIO  # 1.5

# Confidence-tiered position size multipliers — dynamic_sizer.py
# Raised (2026-07-02): HIGH 1.5→1.8, MEDIUM 1.2→1.3 to make position size
# more proportional to confidence. LOW stays at 1.0.
SIZE_MULTIPLIER_HIGH_CONFIDENCE = Decimal("1.8")
SIZE_MULTIPLIER_MEDIUM_CONFIDENCE = Decimal("1.3")
SIZE_MULTIPLIER_LOW_CONFIDENCE = Decimal("1.0")
SIZE_MULTIPLIER_BELOW_MIN = Decimal("0.7")

# Volatility classification ATR% tiers — dynamic_sizer.py
VOLATILITY_TIER_EXTREME_ATR_PCT = Decimal("5")
VOLATILITY_TIER_HIGH_ATR_PCT = Decimal("3")
VOLATILITY_TIER_LOW_ATR_PCT = Decimal("1.5")
VOLATILITY_SIZE_EXTREME = Decimal("0.3")
VOLATILITY_SIZE_HIGH = Decimal("0.5")
VOLATILITY_SIZE_NORMAL = Decimal("0.8")
VOLATILITY_SIZE_LOW = Decimal("1.0")

# Heat-tiered sizing multipliers — dynamic_sizer.py
HEAT_SIZE_CRITICAL = Decimal("0.5")
HEAT_SIZE_HOT = Decimal("0.7")
HEAT_SIZE_WARM = Decimal("0.9")
HEAT_SIZE_COOL = Decimal("1.0")
PORTFOLIO_HEAT_WARM_PCT = Decimal("20")  # warm heat threshold

# Win-rate streak multipliers — dynamic_sizer.py
WIN_RATE_HOT = Decimal("70")
WIN_RATE_COLD = Decimal("30")
WIN_RATE_HOT_MULTIPLIER = Decimal("1.1")
WIN_RATE_COLD_MULTIPLIER = Decimal("0.8")
WIN_RATE_LOOKBACK_TRADES = 10

# Regime capital multipliers — dynamic_sizer.py
RANGING_REGIME_CAPITAL_MULTIPLIER = Decimal("0.5")
HIGH_VOLATILITY_REGIME_CAPITAL_MULTIPLIER = Decimal("0.3")

# TP3 ATR multiplier (TP1 and TP2 already have constants above)
TP3_ATR_MULTIPLIER = Decimal("5.0")

# Report lookback windows (minutes) — shared by position_monitor.py & smart_exit.py
TECHNICAL_REPORT_LOOKBACK_MINUTES = 30
SENTIMENT_REPORT_LOOKBACK_MINUTES = 60

# ATR fallback percentage — shared by position_monitor.py & risk_manager.py
DEFAULT_ATR_FALLBACK_PCT = Decimal("0.02")

# AI cache TTL (hours) — shared across technical analyzer, news analyzer, classifier, ai_cache
AI_CACHE_TTL_HOURS = 1

# Crypto quantity precision (8 decimals) — risk_manager.py
CRYPTO_QUANTITY_PRECISION = Decimal("0.00000001")

# Correlation data points — correlation_checker.py
MIN_CORRELATION_DATA_POINTS = 15
CORRELATION_LOOKBACK_DAYS = 30

# Risk score multipliers — risk_management/main.py
RISK_SCORE_CONFIDENCE_PENALTY_MULT = Decimal("0.35")
RISK_SCORE_VOLATILITY_PENALTY_MULT = Decimal("8")
RISK_SCORE_HEAT_PENALTY_MULT = Decimal("0.60")
RISK_SCORE_RR_BONUS_MULT = Decimal("10")

# ---------------------------------------------------------------------------
# Broker Execution & Live Trading Constants (IBKR)
# ---------------------------------------------------------------------------
# Live trading is OFF by default; reconciliation trips it to False and
# persists that in runtime_config across restarts.
LIVE_TRADING_ENABLED: bool = False

# Live order band and concurrency cap. Previously hard-coded "test
# calibration" values (CODE_REVIEW_FINDINGS 7.5) — now env-overridable so a
# production operator can raise them via the environment without editing
# code. Defaults stay conservative (fail-safe): the $15-$20 band matches
# IBKR's minimum cash-order notional and keeps live test orders tiny; one
# concurrent live position is the safest possible default. These are
# enforced locally by agents/broker_execution/execution_adapter.py and used
# as the live-mode sizing band by agents/risk_management/dynamic_sizer.py.
MIN_LIVE_ORDER_NOTIONAL_USD = Decimal(
    os.environ.get("MIN_LIVE_ORDER_NOTIONAL_USD", "15.00")
)
MAX_LIVE_ORDER_NOTIONAL_USD = Decimal(
    os.environ.get("MAX_LIVE_ORDER_NOTIONAL_USD", "20.00")
)
MAX_LIVE_CONCURRENT_POSITIONS: int = int(
    os.environ.get("MAX_LIVE_CONCURRENT_POSITIONS", "1")
)
BROKER_SESSION_CHECK_INTERVAL_SECONDS: int = 60
RECONCILIATION_INTERVAL_SECONDS: int = 300
MAX_RECONCILIATION_MISMATCH_USD = Decimal("1.00")
