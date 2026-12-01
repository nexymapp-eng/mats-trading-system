"""Typed, fail-closed loader for ``params.yaml`` — the single source of truth.

Rule R5: every governing constant is read from params.yaml and nowhere else;
zero magic numbers in code. Rule R1: ``paper_only`` and ``paper_mode`` are
locked to true — the loader refuses any config that flips either. Rule R7:
``uses_ai_signal`` and ``ai_advisor.writes_to_decision_path`` are locked to
false.

The loader raises :class:`ParamsError` on any missing field, wrong type, or
out-of-range value (fail-closed, R2). Callers must refuse to boot when it
raises — a running trader with unvalidated parameters is worse than a stopped
one.

Boot-time range checks are structural sanity (they reject nonsense configs);
they never rewrite or coerce plan-approved values.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    StrictBool,
    StrictInt,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)

# Anchored to this file's location so the default is independent of the
# process working directory.
DEFAULT_PARAMS_PATH: Path = Path(__file__).resolve().parents[2] / "params.yaml"

_SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")
_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class ParamsError(Exception):
    """Raised when params.yaml is missing, incomplete, or invalid."""


def _require_non_empty(value: str, field: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise ValueError(f"{field} must be a non-empty string")
    return stripped


def _require_hhmm(value: str, field: str) -> str:
    if not _HHMM_RE.match(value):
        raise ValueError(f"{field} must be an 'HH:MM' time, got {value!r}")
    return value


def _hhmm_minutes(value: str) -> int:
    hours, minutes = value.split(":")
    return int(hours) * 60 + int(minutes)


class Meta(BaseModel):
    """Identity block: semantic version + mandatory change attribution."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    version: str
    changed_by: str
    change_reason: str

    @field_validator("version")
    @classmethod
    def _check_version(cls, value: str) -> str:
        value = _require_non_empty(value, "meta.version")
        if not _SEMVER_RE.match(value):
            raise ValueError("meta.version must look like 'X.Y.Z'")
        return value

    @field_validator("changed_by", "change_reason")
    @classmethod
    def _check_attribution(cls, value: str, info: ValidationInfo) -> str:
        return _require_non_empty(value, f"meta.{info.field_name}")


class Mode(BaseModel):
    """Paper-only locks (R1) and the reference equity every ratio derives from.

    ``paper_mode`` is the governing ``PAPER_MODE`` switch the trading-core
    kernel reads at boot (session P0-14, step 4) — it replaces the dead
    legacy ``PAPER_TRADING_MODE`` environment read (shared/config.py:105).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    paper_only: StrictBool
    paper_mode: StrictBool
    reference_equity: float

    @field_validator("paper_only", "paper_mode")
    @classmethod
    def _paper_is_locked(cls, value: bool, info: ValidationInfo) -> bool:
        if not value:
            raise ValueError(
                f"mode.{info.field_name}=false is forbidden (R1): unlocking requires "
                "the written Phase-F decision and the readiness card, outside agent "
                "scope"
            )
        return value

    @field_validator("reference_equity")
    @classmethod
    def _positive_equity(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("mode.reference_equity must be > 0")
        return value


class Session(BaseModel):
    """Regular trading session window in exchange-local wall time."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    open: str
    close: str

    @field_validator("open", "close")
    @classmethod
    def _check_hhmm(cls, value: str, info: ValidationInfo) -> str:
        return _require_hhmm(value, f"market.session.{info.field_name}")


class Market(BaseModel):
    """Single market (ADR-001: US equities) and its calendar/timezone."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    calendar: str
    timezone: str
    session: Session

    @field_validator("calendar", "timezone")
    @classmethod
    def _check_non_empty(cls, value: str, info: ValidationInfo) -> str:
        return _require_non_empty(value, f"market.{info.field_name}")


class RiskPerTrade(BaseModel):
    """Fixed-fraction risk budget per position."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    mode: Literal["fixed_fraction"]
    fraction: float

    @field_validator("fraction")
    @classmethod
    def _check_fraction_range(cls, value: float) -> float:
        if not 0 < value <= 0.05:
            raise ValueError(
                "risk.fraction must be in (0, 0.05] (0.05 = 5% absolute ceiling)"
            )
        return value


class Sizing(BaseModel):
    """Size is derived from the risk budget — never the reverse (FIX-C2, §4.4)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    method: Literal["risk_budget"]
    stop_type: Literal["market"]
    worst_case_buffer_bps: StrictInt
    min_stop_to_spread_k: float
    atr_stop_multiplier: float
    min_stop_pct_of_price: float

    @field_validator("worst_case_buffer_bps")
    @classmethod
    def _positive_buffer(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("sizing.worst_case_buffer_bps must be > 0")
        return value

    @field_validator("min_stop_to_spread_k")
    @classmethod
    def _positive_k(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("sizing.min_stop_to_spread_k must be > 0")
        return value

    @field_validator("atr_stop_multiplier")
    @classmethod
    def _positive_atr_multiplier(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("sizing.atr_stop_multiplier must be > 0")
        return value

    @field_validator("min_stop_pct_of_price")
    @classmethod
    def _check_min_stop_pct(cls, value: float) -> float:
        if not 0 < value <= 1.0:
            raise ValueError("sizing.min_stop_pct_of_price must be in (0, 1.0]")
        return value


class Position(BaseModel):
    """Concurrency cap and the notional ceiling that can only shrink size."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    max_concurrent: StrictInt
    max_notional_pct_of_equity: float
    min_notional: float
    allow_overnight: StrictBool

    @field_validator("max_concurrent")
    @classmethod
    def _check_concurrency_range(cls, value: int) -> int:
        if not 1 <= value <= 10:
            raise ValueError("position.max_concurrent must be in [1, 10]")
        return value

    @field_validator("max_notional_pct_of_equity")
    @classmethod
    def _check_notional_pct(cls, value: float) -> float:
        if not 0 < value <= 1.0:
            raise ValueError("position.max_notional_pct_of_equity must be in (0, 1.0]")
        return value

    @field_validator("min_notional")
    @classmethod
    def _positive_min_notional(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("position.min_notional must be > 0")
        return value

    @field_validator("allow_overnight")
    @classmethod
    def _eod_flat_is_mandatory(cls, value: bool) -> bool:
        if value:
            raise ValueError(
                "position.allow_overnight=true is forbidden: EOD Flat is mandatory "
                "(§4.3 / §7.6) and can only change with an owner-level decision"
            )
        return value


class Stops(BaseModel):
    """Daily / weekly / kill-switch halt thresholds, strictly increasing."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    daily_halt_pct: float
    weekly_halt_pct: float
    kill_switch_pct: float
    three_losing_days: Literal["pause"]

    @field_validator("daily_halt_pct", "weekly_halt_pct", "kill_switch_pct")
    @classmethod
    def _check_pct_range(cls, value: float, info: ValidationInfo) -> float:
        if not 0 < value <= 1.0:
            raise ValueError(f"stops.{info.field_name} must be in (0, 1.0]")
        return value

    @model_validator(mode="after")
    def _check_threshold_ordering(self) -> Stops:
        if not self.daily_halt_pct < self.weekly_halt_pct < self.kill_switch_pct:
            raise ValueError(
                "stops thresholds must satisfy daily_halt < weekly_halt < kill_switch"
            )
        return self


class Heat(BaseModel):
    """Portfolio-heat thresholds as fractions of equity, strictly increasing.

    warm/hot/critical mirror the legacy graduated classification
    (agents/risk_management/portfolio_heat.py:18-26) with values moved into
    params.yaml by P0-4 (R5 — zero magic numbers in core/risk).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    warm: float
    hot: float
    critical: float

    @field_validator("warm", "hot", "critical")
    @classmethod
    def _check_pct_range(cls, value: float, info: ValidationInfo) -> float:
        if not 0 < value <= 1.0:
            raise ValueError(f"heat.{info.field_name} must be in (0, 1.0]")
        return value

    @model_validator(mode="after")
    def _check_threshold_ordering(self) -> Heat:
        if not self.warm < self.hot < self.critical:
            raise ValueError("heat thresholds must satisfy warm < hot < critical")
        return self


class Risk(BaseModel):
    """Everything the risk module is allowed to read (FIX-A2: one source)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    risk_per_trade: RiskPerTrade
    sizing: Sizing
    position: Position
    stops: Stops
    heat: Heat
    cooldown_after_daily_halt_hours: StrictInt
    cooldown_after_trade_close_hours: StrictInt

    @field_validator("cooldown_after_daily_halt_hours")
    @classmethod
    def _non_negative_cooldown(cls, value: int) -> int:
        if value < 0:
            raise ValueError("risk.cooldown_after_daily_halt_hours must be >= 0")
        return value

    @field_validator("cooldown_after_trade_close_hours")
    @classmethod
    def _non_negative_trade_cooldown(cls, value: int) -> int:
        if value < 0:
            raise ValueError("risk.cooldown_after_trade_close_hours must be >= 0")
        return value


class Execution(BaseModel):
    """Entry order type, slippage guard and the EOD flatten timeline."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    entry_order_type: Literal["marketable_limit"]
    max_entry_slippage_bps: StrictInt
    eod_flatten_time_et: str
    eod_flatten_deadline_et: str
    no_new_entries_after_et: str
    forced_exit_tier: Literal["primary"]

    @field_validator("max_entry_slippage_bps")
    @classmethod
    def _positive_slippage(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("execution.max_entry_slippage_bps must be > 0")
        return value

    @field_validator(
        "eod_flatten_time_et", "eod_flatten_deadline_et", "no_new_entries_after_et"
    )
    @classmethod
    def _check_hhmm(cls, value: str, info: ValidationInfo) -> str:
        return _require_hhmm(value, f"execution.{info.field_name}")


class Pipeline(BaseModel):
    """Decision-pipeline mechanics (P0-6 fail-closed risk gate)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    risk_check_timeout_ms: StrictInt

    @field_validator("risk_check_timeout_ms")
    @classmethod
    def _sane_timeout(cls, value: int) -> int:
        if not 0 < value <= 60_000:
            raise ValueError("pipeline.risk_check_timeout_ms must be in (0, 60000]")
        return value


class SellFees(BaseModel):
    """§6.3 sell-side regulatory fees, applied for real (never skipped).

    ``sec_fee_per_million`` and ``taf_per_share`` are the §6.3 literal
    figures; ``taf_max_per_order`` is the documented owner decision of
    2026-09-16 (P1-2 ready plan later-1).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    sec_fee_per_million: float
    taf_per_share: float
    taf_max_per_order: float

    @field_validator("sec_fee_per_million", "taf_per_share", "taf_max_per_order")
    @classmethod
    def _positive_fee(cls, value: float, info: ValidationInfo) -> float:
        if value <= 0:
            raise ValueError(f"costs.sell_fees.{info.field_name} must be > 0")
        return value


class Slippage(BaseModel):
    """§6.3 entry slippage model: half-spread + square-root size impact.

    ``base_spread_bps`` and ``k_size_impact`` are the documented owner
    decision of 2026-09-16 (P1-2 ready plan later-1). ``adv_min_shares``
    reuses the §7.5 liquidity screen (ADV > 10M shares) as the size-impact
    calibration floor: names below it are refused by the model instead of
    receiving an uncalibrated slippage estimate (R2 fail-closed).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    base_spread_bps: float
    k_size_impact: float
    adv_min_shares: float

    @field_validator("base_spread_bps", "k_size_impact")
    @classmethod
    def _non_negative(cls, value: float, info: ValidationInfo) -> float:
        if value < 0:
            raise ValueError(f"costs.slippage.{info.field_name} must be >= 0")
        return value

    @field_validator("adv_min_shares")
    @classmethod
    def _positive_adv(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("costs.slippage.adv_min_shares must be > 0")
        return value


class Costs(BaseModel):
    """Backtest cost model constants (FIX-B2 historical layer, §6.3).

    Sell-side fees are applied for real: the SEC fee is charged per
    million dollars of sell notional and the TAF per share with a hard
    per-order cap. Entry slippage is half the base spread plus a square
    root size-impact term over ADV. Fail-closed calibration: the size
    impact model refuses names below the ADV floor instead of emitting
    an uncalibrated number (R2). Values originate from §6.3 literals and
    the documented owner decision of 2026-09-16 (P1-2 later-1).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    sell_fees: SellFees
    slippage: Slippage


class EodFlattenMonitor(BaseModel):
    """EOD Flatten state machine mechanics (P0-15, FIX-C3 / §7.6).

    Only the machine's MECHANICS live here: the classified reason-code
    vocabulary (the literal §7.6 state names, logged on every transition),
    the §7.6-mandated verify/sell-retry cadence (10 seconds), and a hard
    cap on any single ``evaluate`` call. The governing TIMES the machine
    fires at (14:00 idle / 15:15 no-entry / 15:45 flatten / 16:00 close /
    16:05 deadline) are the pre-existing ``market.session`` and
    ``execution`` blocks — one source per fact (R5).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    reason_idle: str
    reason_no_entry: str
    reason_flatten_issued: str
    reason_verifying: str
    reason_reconciling: str
    reason_flat_confirmed: str
    reason_flatten_failed: str
    reason_eod_check_unavailable: str
    verify_poll_seconds: StrictInt
    eod_check_timeout_s: StrictInt

    @field_validator(
        "reason_idle",
        "reason_no_entry",
        "reason_flatten_issued",
        "reason_verifying",
        "reason_reconciling",
        "reason_flat_confirmed",
        "reason_flatten_failed",
        "reason_eod_check_unavailable",
    )
    @classmethod
    def _non_empty_reason(cls, value: str, info: ValidationInfo) -> str:
        return _require_non_empty(value, f"monitors.eod_flatten.{info.field_name}")

    @field_validator("verify_poll_seconds")
    @classmethod
    def _sane_poll(cls, value: int) -> int:
        if not 1 <= value <= 60:
            raise ValueError(
                "monitors.eod_flatten.verify_poll_seconds must be in [1, 60]"
            )
        return value

    @field_validator("eod_check_timeout_s")
    @classmethod
    def _sane_eod_timeout(cls, value: int) -> int:
        if not 0 < value <= 60:
            raise ValueError(
                "monitors.eod_flatten.eod_check_timeout_s must be in (0, 60]"
            )
        return value


class AuditRecord(BaseModel):
    """One optimistic-lock write attempt on a system_state key (P0-15).

    Captured by the system-state store on every versioned write so the
    freeze/confirm trail stays auditable: the expected version the caller
    read, the version after the write, the total attempts, the machine's
    classified reason code, and whether the write survived the race at all.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    expected_version: StrictInt
    version_after: StrictInt | None
    attempts: StrictInt
    reason_code: str
    won: bool


class HaltAttemptRecord(BaseModel):
    """One freeze attempt on the trading_halt key (P0-15, L6).

    Version 0 of the halt row is load-bearing: the boot gate refuses to
    proceed unless the frozen halt is the very first write (expected
    version 0) — a halt that had to overwrite a competing state was not
    written cleanly and must surface as a classified failure, never as a
    silent success.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    expected_version: StrictInt
    version_after: StrictInt | None
    attempts: StrictInt
    reason_code: str
    won: bool

    @field_validator("expected_version")
    @classmethod
    def _freeze_must_be_first_write(cls, value: int) -> int:
        if value != 0:
            raise ValueError(
                "HaltAttemptRecord.expected_version must be 0: freezing the halt "
                "over a competing state is a classified failure, not a success"
            )
        return value


class Monitors(BaseModel):
    """Monitor mechanics (P0-15): the only config the EOD state machine reads."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    eod_flatten: EodFlattenMonitor


class Regime(BaseModel):
    """ADX/ATR regime thresholds (boundaries shared with the weak band)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    adx_trending: float
    adx_weak: list[float]
    adx_ranging_max: float
    atr_spike: float

    @field_validator("adx_trending", "adx_ranging_max", "atr_spike")
    @classmethod
    def _positive(cls, value: float, info: ValidationInfo) -> float:
        if value <= 0:
            raise ValueError(f"strategy.regime.{info.field_name} must be > 0")
        return value

    @model_validator(mode="after")
    def _check_regime_bands(self) -> Regime:
        if len(self.adx_weak) != 2 or not self.adx_weak[0] < self.adx_weak[1]:
            raise ValueError(
                "strategy.regime.adx_weak must be exactly [low, high] with low < high"
            )
        if self.adx_ranging_max > self.adx_weak[0]:
            raise ValueError(
                "strategy.regime.adx_ranging_max must be <= adx_weak[0] (shared boundary)"
            )
        return self


class TrendFilter(BaseModel):
    """EMA trend filter (fast must be the smaller window)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    ema_fast: StrictInt
    ema_slow: StrictInt
    require_alignment: StrictBool

    @field_validator("ema_fast", "ema_slow")
    @classmethod
    def _positive_windows(cls, value: int, info: ValidationInfo) -> int:
        if value <= 0:
            raise ValueError(f"strategy.trend_filter.{info.field_name} must be > 0")
        return value

    @model_validator(mode="after")
    def _check_window_ordering(self) -> TrendFilter:
        if self.ema_fast >= self.ema_slow:
            raise ValueError("strategy.trend_filter.ema_fast must be < ema_slow")
        return self


class ScoreWeights(BaseModel):
    """Legacy signal weights (risk_constants.py:46-48) — verbatim port."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    technical: float
    sentiment: float
    pattern: float


class ScoreConsensus(BaseModel):
    """Analyzer consensus formula constants (analyzer.py:44-70)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    bullish_ratio: float
    base_confidence: float
    confidence_span: float
    neutral_confidence: float


class ScoreMinimums(BaseModel):
    """Hard-rejection minimums (risk_constants.py:53-55, :207)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    technical_confidence: float
    ai_confidence: float
    adx: float
    sentiment_confidence: float


class ScorePenalties(BaseModel):
    """Pre-trade soft penalty/bonus ladder (workflow.py:286-390, cap :1254)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    primary_tf_bearish: int
    low_sent_conf: int
    downtrend_mtf_bullish: int
    downtrend_mtf_bearish: int
    price_below_ema21: int
    ema9_below_ema21: int
    low_volume: int
    high_volume_bonus: int
    sr_proximity: int
    sentiment_confirms_bonus: int
    sentiment_contradicts: int
    max_penalty: int


class Score(BaseModel):
    """The legacy score composition constants (P1-5, owner order E-B-1)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    weights: ScoreWeights
    consensus: ScoreConsensus
    minimums: ScoreMinimums
    penalties: ScorePenalties


class Strategy(BaseModel):
    """Pure strategy constants; AI must never appear in the signal path (R7)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    execution_timeframes: list[str]
    context_timeframes: list[str]
    regime: Regime
    trend_filter: TrendFilter
    min_score: float
    confirmation_patterns: list[str]
    uses_ai_signal: StrictBool
    score: Score

    @field_validator(
        "execution_timeframes", "context_timeframes", "confirmation_patterns"
    )
    @classmethod
    def _check_non_empty_strings(
        cls, value: list[str], info: ValidationInfo
    ) -> list[str]:
        if not value or any(not item.strip() for item in value):
            raise ValueError(
                f"strategy.{info.field_name} must be a non-empty list of strings"
            )
        return value

    @field_validator("execution_timeframes")
    @classmethod
    def _unique_timeframes(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError(
                "strategy.execution_timeframes must not contain duplicates"
            )
        return value

    @model_validator(mode="after")
    def _check_timeframe_matrix_disjointness(self) -> Strategy:
        """The matrix must be disjoint (FIX-A7): a context frame such as ``1d``
        appearing as executable is the exact legacy defect this validator makes
        unrepresentable at load time."""
        overlap = set(self.execution_timeframes) & set(self.context_timeframes)
        if overlap:
            raise ValueError(
                "strategy.execution_timeframes and strategy.context_timeframes "
                f"must be disjoint (FIX-A7); overlap: {sorted(overlap)}"
            )
        return self

    @field_validator("min_score")
    @classmethod
    def _check_min_score(cls, value: float) -> float:
        if not 0 <= value <= 100:
            raise ValueError("strategy.min_score must be in [0, 100]")
        return value

    @field_validator("uses_ai_signal")
    @classmethod
    def _ai_signal_forbidden(cls, value: bool) -> bool:
        if value:
            raise ValueError(
                "strategy.uses_ai_signal=true is forbidden (R7): Gemma never touches the decision path"
            )
        return value


class HaramScreenEntry(BaseModel):
    """One banned-substring screen entry with its documented reason."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    substring: str
    reason: str

    @field_validator("substring", "reason")
    @classmethod
    def _non_empty(cls, value: str, info: ValidationInfo) -> str:
        return _require_non_empty(value, f"haram_industry_substrings.{info.field_name}")


class StaticScreens(BaseModel):
    """Static haram screens (P0-12): sector/industry names + industry substrings.

    Values are ported verbatim from the legacy shariah agent's criteria lists
    (Master-Plan §7.5 static list; §11.1 auto-filters). Names are matched
    case-insensitively by ``core/compliance/static_filters.py`` — this model
    only validates that every name/substring carries a non-empty reason.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    haram_sectors: dict[str, str]
    haram_industries: dict[str, str]
    haram_industry_substrings: list[HaramScreenEntry]

    @model_validator(mode="after")
    def _check_name_reason_pairs(self) -> StaticScreens:
        for mapping_name, mapping in (
            ("haram_sectors", self.haram_sectors),
            ("haram_industries", self.haram_industries),
        ):
            for name, reason in mapping.items():
                if not name.strip() or not reason.strip():
                    raise ValueError(
                        f"compliance.shariah_gate.static_screens.{mapping_name} "
                        "must map non-empty names to non-empty reasons"
                    )
        return self


class ShariahGate(BaseModel):
    """Human-approval gate constants (R8) and the §11.1 re-review horizon."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    re_review_months: StrictInt
    static_screens: StaticScreens

    @field_validator("re_review_months")
    @classmethod
    def _sane_horizon(cls, value: int) -> int:
        if not 1 <= value <= 120:
            raise ValueError(
                "compliance.shariah_gate.re_review_months must be in [1, 120]"
            )
        return value


class Compliance(BaseModel):
    """Shariah compliance constants: the only config the R8 gate may read."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    shariah_gate: ShariahGate


class AiAdvisor(BaseModel):
    """Monitoring-only AI layer; never called from the pipeline (R7)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    enabled: StrictBool
    gemma_model: str
    daily_budget_requests: StrictInt
    writes_to_decision_path: StrictBool

    @field_validator("gemma_model")
    @classmethod
    def _check_model_name(cls, value: str) -> str:
        return _require_non_empty(value, "ai_advisor.gemma_model")

    @field_validator("daily_budget_requests")
    @classmethod
    def _non_negative_budget(cls, value: int) -> int:
        if value < 0:
            raise ValueError("ai_advisor.daily_budget_requests must be >= 0")
        return value

    @field_validator("writes_to_decision_path")
    @classmethod
    def _decision_path_forbidden(cls, value: bool) -> bool:
        if value:
            raise ValueError(
                "ai_advisor.writes_to_decision_path=true is forbidden (R7): the advisor "
                "reports and warns, it never writes into the decision path"
            )
        return value


class Params(BaseModel):
    """Root of the validated parameters tree."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    meta: Meta
    mode: Mode
    market: Market
    risk: Risk
    execution: Execution
    costs: Costs
    pipeline: Pipeline
    monitors: Monitors
    strategy: Strategy
    compliance: Compliance
    ai_advisor: AiAdvisor

    @model_validator(mode="after")
    def _check_cross_block_consistency(self) -> Params:
        session_open = _hhmm_minutes(self.market.session.open)
        session_close = _hhmm_minutes(self.market.session.close)
        no_new_entries = _hhmm_minutes(self.execution.no_new_entries_after_et)
        flatten = _hhmm_minutes(self.execution.eod_flatten_time_et)
        deadline = _hhmm_minutes(self.execution.eod_flatten_deadline_et)
        if not session_open < no_new_entries < flatten < session_close < deadline:
            raise ValueError(
                "timing chain must satisfy session.open < no_new_entries_after "
                "< eod_flatten < session.close < eod_flatten_deadline"
            )
        return self


def load_params(path: str | Path = DEFAULT_PARAMS_PATH) -> Params:
    """Load and validate params.yaml; raise ParamsError on anything suspect."""
    params_path = Path(path)
    if not params_path.is_file():
        raise ParamsError(f"params file not found: {params_path}")
    try:
        raw: Any = yaml.safe_load(params_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ParamsError(f"cannot read params file {params_path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ParamsError(
            f"params file {params_path} must contain a YAML mapping at top level"
        )
    try:
        return Params.model_validate(raw)
    except ValidationError as exc:
        raise ParamsError(f"invalid params.yaml {params_path}:\n{exc}") from exc


def params_fingerprint(params: Params) -> str:
    """Deterministic sha256 of the validated content (canonical JSON).

    Attached to every decision record from P0 onward so any config drift is
    provable in the audit trail. Hashing the validated model (not the raw
    bytes) keeps the fingerprint stable across comment/whitespace edits while
    still changing with any value change.
    """
    canonical = json.dumps(
        params.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256(canonical.encode("utf-8")).hexdigest()


@lru_cache(maxsize=1)
def get_params() -> Params:
    """Cached accessor for the repository params.yaml (tests may cache_clear)."""
    return load_params(DEFAULT_PARAMS_PATH)


__all__ = [
    "DEFAULT_PARAMS_PATH",
    "AuditRecord",
    "Compliance",
    "Costs",
    "EodFlattenMonitor",
    "HaltAttemptRecord",
    "HaramScreenEntry",
    "Heat",
    "Market",
    "Meta",
    "Mode",
    "Monitors",
    "Params",
    "ParamsError",
    "Pipeline",
    "Risk",
    "Session",
    "ShariahGate",
    "Sizing",
    "Slippage",
    "StaticScreens",
    "Stops",
    "Strategy",
    "get_params",
    "load_params",
    "params_fingerprint",
]
