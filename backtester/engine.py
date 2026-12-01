"""Event-driven backtest engine — bar-by-bar replay (§6.2, live in P1-3).

The Golden Rule (§6.2) is structural here: every stage of every decision
runs through the SAME live modules the trading kernel uses —
``core/pipeline/stages.run_pipeline`` (strategy → compliance → risk →
sizing) is called on EVERY replayed bar, ``backtester/fills`` owns every
fill, ``core/risk/limits`` owns the halt ladder and the concurrency cap,
``core/risk/heat`` owns the heat measurement, ``core/strategy/indicators.atr``
owns the ATR(14) the sizing chain consumes. The engine owns ONLY what a
backtest must own: the clock walk, the simulated portfolio ledger, the
simulated pending-entries book, and the append-only decision log. Zero
decision logic lives here — ``backtester/tests/test_engine_golden_rule.py``
pins that boundary (AST + import identity).

Timing (§6.3, no look-ahead, enforced structurally):

- a decision is evaluated on the close of bar ``i`` using only bars
  ``<= i`` — ATR(14) is the live Wilder series' value AT bar ``i``;
- entry execution goes through ``fill_marketable_limit``/``execution_index``,
  which work from bar ``i + 1`` onward — the engine cannot fill on the
  decision bar even by accident (the P1-2 tests pin the fills layer);
- a stop-loss arms on the bar AFTER the entry fill bar (the entry bar's
  range is the order's own working bar — counting it would let a position
  die the bar it was born);
- a WAIT row is confirmed only by ``is_candle_confirmed`` (the live
  §17-2 predicate: a fully closed bar strictly after the signal bar).

Portfolio guards the per-candidate pipeline cannot see (concurrency cap,
halt-ladder boot verdict, heat) are enforced by CALLING the live kernels —
never re-derived. The Shariah approval record is a MANDATORY argument
(R8 fail-closed): the engine refuses to replay a symbol with no documented
human review.

R5 provenance of every constant: thresholds come from ``params.yaml``
through the live ``from_params`` builders; the only named constants here
are (a) the §4.4 spec literal ATR(14) window and (b) the three
confirmation-gate defaults documented in ``core/strategy/rules_engine.py:
144-145`` (``strong_score_margin=10``, ``sr_proximity_pct=0.3``,
``expiry=120``) — recorded R5 debt, migration into params is the session
later-list item; the engine quotes them and invents no other number.
Unit conversions (``_BPS``) are conversions, not thresholds.

Purity (C6): no DB/HTTP access, no wall-clock reads — every timestamp is
a bar timestamp and the approval record is injected. Identical bars +
params yield an identical replay (determinism-test-pinned).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, cast
from zoneinfo import ZoneInfo

import pandas as pd
from core.config.params import params_fingerprint
from core.pipeline.stages import (
    PipelineAdapters,
    PipelineConfig,
    PipelineInputs,
    PipelineStage,
    run_pipeline,
)
from core.risk.cooldown import CooldownConfig, CooldownRecord
from core.risk.heat import (
    HeatThresholds,
    OpenPositionRisk,
    PositionSide,
    measure_portfolio_heat,
)
from core.risk.limits import (
    HaltLevel,
    RiskLimits,
    check_concurrent_positions,
    evaluate_halts,
)
from core.risk.sizing import SizingConfig
from core.strategy.indicators import (
    atr,
    classify_volume_trend,
    ema,
    obv,
    rsi,
)
from core.strategy.patterns import detect_patterns_batch, score_patterns
from core.strategy.rules_engine import (
    ClosedBar,
    PendingRow,
    Side,
    StrategySignal,
    is_candle_confirmed,
)
from core.strategy.smart_exit import (
    LEGACY_SPEC,
    SmartExitInputs,
    evaluate_smart_exit_decision,
)

from backtester.fills import (
    FillRecord,
    FillStatus,
    fill_eod_close,
    fill_marketable_limit,
    fill_stop,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from core.compliance.gate import GateReviewRecord
    from core.config.params import Params

__all__ = [
    "ATR14_PERIOD",
    "BarData",
    "DecisionLogEntry",
    "Position",
    "SimResult",
    "TradeRecord",
    "run_backtest",
]

#: The §4.4 sizing chain consumes "atr14" verbatim — the window is the
#: spec constant, not a tunable (params carries its multiplier, not 14).
ATR14_PERIOD = 14

# Smart-exit feature spec constants (P1-5-R2 — legacy literals, the same
# R5-debt class as ATR14_PERIOD; migration into params is the P1-9 item):
RSI14_PERIOD_EXIT = 14  # legacy agents/technical_analysis/indicators.py:467
VOLUME_MA20_EXIT = 20  # legacy VOL_SMA_20 (indicators.py:493-494)
PATTERN_LOOKBACK_EXIT = 5  # legacy detect default: min(5, len(df))
VOLUME_TREND_BAND_PCT = 5.0  # legacy _classify_volume_trend ±5% bands

# Confirmation-gate legacy defaults (core/strategy/rules_engine.py:144-145
# docstring) — recorded R5 debt: migration into params.yaml is the session
# later-list item; the engine quotes them, never invents others.
STRONG_SCORE_MARGIN_DEFAULT = 10.0
SR_PROXIMITY_PCT_DEFAULT = 0.3
PENDING_EXPIRY_MINUTES_DEFAULT = 120

# Unit conversion (1 bp = 1e-4 of price) — not a model constant.
_BPS = 10_000.0

# Engine-level classified stop stage, OUTSIDE the pipeline's own seven:
# the engine's portfolio guard (max_concurrent) refuses EXECUTION after a
# fully-passing pipeline verdict. The kernel's ENTER verdict is preserved
# verbatim in ``signal`` — the log shows both authorities honestly.
_STOP_CONCURRENCY = "engine_concurrency_limit"


# ─────────────────────────────────────────────────────────────────────────
# Replay inputs
# ─────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class BarData:
    """One symbol's full OHLC replay series with per-bar decision inputs.

    ``close_ts[i]`` is bar ``i``'s OPEN stamp (the worksheet's Alpaca
    convention: the first 5m bar of a 09:30 session is stamped 09:30 and
    closes 09:35). ``scores[i]`` is the combined strategy score the live
    scanner would have published at that bar's close; ``patterns_at``
    carries the detected pattern names per bar (empty = none detected).
    ``volumes`` is the per-bar share volume — required by the smart-exit
    sweep's OBV layer (P1-5-R2); when unprovided the volume-divergence
    signal stays inert at its declared default. The arrays are tuples —
    a replay series is immutable by construction.

    Raises:
        ValueError: on mismatched lengths, naive or non-increasing
            timestamps, non-positive closes/scores, or incoherent OHLC
            (fail-closed — a malformed series must never replay silently).
    """

    symbol: str
    close_ts: tuple[datetime, ...]
    opens: tuple[float, ...]
    highs: tuple[float, ...]
    lows: tuple[float, ...]
    closes: tuple[float, ...]
    scores: tuple[float, ...]
    patterns_at: tuple[tuple[str, ...], ...] = ()
    mtf_aligned: bool = True
    volumes: tuple[float, ...] = ()

    def __post_init__(self) -> None:
        lengths = {
            len(self.close_ts),
            len(self.opens),
            len(self.highs),
            len(self.lows),
            len(self.closes),
            len(self.scores),
            len(self.patterns_at) if self.patterns_at else len(self.closes),
        }
        if self.volumes and len(self.volumes) != len(self.closes):
            raise ValueError(
                f"BarData volumes must match the bar count, got "
                f"{len(self.volumes)} vs {len(self.closes)} — fail-closed"
            )
        if len(lengths) != 1:
            raise ValueError(
                f"BarData arrays must share one length, got {sorted(lengths)}"
            )
        if not self.symbol.strip():
            raise ValueError("BarData.symbol must be non-empty — fail-closed")
        if self.close_ts and self.close_ts[0].tzinfo is None:
            raise ValueError("BarData timestamps must be timezone-aware — fail-closed")
        for i in range(1, len(self.close_ts)):
            if self.close_ts[i] <= self.close_ts[i - 1]:
                raise ValueError(
                    f"BarData timestamps must strictly increase at {i}: "
                    f"{self.close_ts[i - 1]} -> {self.close_ts[i]}"
                )
        for i, close in enumerate(self.closes):
            if not math.isfinite(close) or close <= 0:
                raise ValueError(f"BarData close[{i}] must be finite > 0, got {close}")
            if not math.isfinite(self.scores[i]) or self.scores[i] <= 0:
                raise ValueError(
                    f"BarData score[{i}] must be finite > 0, got {self.scores[i]}"
                )
        for i, (open_, high, low) in enumerate(
            zip(self.opens, self.highs, self.lows, strict=True)
        ):
            if not math.isfinite(open_) or open_ <= 0:
                raise ValueError(f"BarData open[{i}] must be finite > 0, got {open_}")
            if high < max(open_, self.closes[i]) or low > min(open_, self.closes[i]):
                raise ValueError(
                    f"BarData OHLC incoherent at bar {i}: high/low must bracket "
                    "open/close — fail-closed"
                )

    def patterns(self, i: int) -> tuple[str, ...]:
        """Detected pattern names at bar ``i`` (empty when unprovided)."""
        if not self.patterns_at:
            return ()
        return self.patterns_at[i]


# ─────────────────────────────────────────────────────────────────────────
# Simulation records
# ─────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class DecisionLogEntry:
    """One append-only decision-log row — §6.2 item 4.

    ``params_fingerprint`` is MANDATORY on every row (the P0-1 feature's
    first live consumer): a decision without the exact params version that
    produced it is unauditable and therefore not a valid row.
    """

    bar_index: int
    close_ts: datetime
    symbol: str
    side: Side
    combined_score: float
    signal: str  # StrategySignal value (the KERNEL's verdict, always)
    stopped_at: str  # PipelineStage value, or the engine_ classified stage
    stage_reasons: dict[str, str]
    params_fingerprint: str
    intended_qty: float
    intended_notional: float
    heat_level: str  # HeatLevel value at the decision bar


@dataclass(frozen=True)
class Position:
    """One open simulated position (the portfolio's long book).

    ``entry_price`` is the narrowed float price of the FILLED entry
    record — a position cannot exist on an unfilled order, so the
    optional price is narrowed once, fail-closed, at open time.
    """

    symbol: str
    qty: float
    entry_fill: FillRecord
    entry_price: float
    stop_price: float
    entry_bar_index: int
    opened_ts: datetime


@dataclass(frozen=True)
class TradeRecord:
    """One closed round-trip with its exact fill records (§6.3 audit)."""

    symbol: str
    side: Side
    qty: float
    entry_fill: FillRecord
    exit_fill: FillRecord
    pnl: float  # exit_notional - exit_fees - entry_notional


@dataclass(frozen=True)
class SimResult:
    """The replay's full audit bundle (determinism/reference-test target)."""

    symbol: str
    bars: int
    params_fingerprint: str
    decisions: tuple[DecisionLogEntry, ...]
    trades: tuple[TradeRecord, ...]
    open_positions: tuple[Position, ...]
    final_equity: float


# ─────────────────────────────────────────────────────────────────────────
# Simulated portfolio ledger (the ONLY mutable state the engine owns)
# ─────────────────────────────────────────────────────────────────────────


class _Ledger:
    """Cash book + open longs + realized-PnL windows + cooldown book.

    Long-only (Side.BUY entries) — the live path's replayed scope; SELL
    entries are a P2+ execution feature and never arise here.
    """

    def __init__(self, symbol: str, cash: float) -> None:
        self.symbol = symbol
        self.cash = cash
        self.positions: list[Position] = []
        self.trades: list[TradeRecord] = []
        self.realized: list[tuple[datetime, float]] = []
        self.cooldowns: list[CooldownRecord] = []

    def open_count(self) -> int:
        return len(self.positions)

    def equity(self, mark_price: float) -> float:
        return self.cash + sum(p.qty * mark_price for p in self.positions)

    def open_position(
        self,
        fill: FillRecord,
        qty: float,
        stop_price: float,
        entry_bar_index: int,
        opened_ts: datetime,
    ) -> Position:
        # A BUY entry carries zero regulatory fees (§6.3 row 1: SELL-side).
        # Only a FILLED record may open a position — the optional fill
        # price is narrowed ONCE here, fail-closed (never a silent None).
        if fill.status != FillStatus.FILLED or fill.fill_price is None:
            raise ValueError(
                f"cannot open a position on an unfilled order ({fill.status}) "
                "— fail-closed"
            )
        entry_price: float = fill.fill_price
        position = Position(
            symbol=self.symbol,
            qty=qty,
            entry_fill=fill,
            entry_price=entry_price,
            stop_price=stop_price,
            entry_bar_index=entry_bar_index,
            opened_ts=opened_ts,
        )
        self.cash -= entry_price * qty
        self.positions.append(position)
        return position

    def close_position(
        self,
        exit_fill: FillRecord,
        closed_ts: datetime,
        position: Position,
    ) -> TradeRecord:
        # The exit belongs to THE TRIGGERING LOT (P1-3-F1): the stop loop
        # fires on a specific position's stop price, so exactly that lot
        # closes. The former pop(0) mispaired stop fills with the OLDEST
        # entry whenever several lots were open — EXP-001's recorded data
        # showed the signature on 575/575 "winners" (an exit above the
        # recorded entry is impossible for any single lot under stop-only
        # exits). Cash flows are pairing-invariant; only the per-trade
        # audit attribution changes.
        if position not in self.positions:
            raise ValueError("cannot close a position that is not open — fail-closed")
        self.positions.remove(position)
        if exit_fill.status != FillStatus.FILLED or exit_fill.fill_price is None:
            raise ValueError(
                f"cannot close a position on an unfilled order ({exit_fill.status}) "
                "— fail-closed"
            )
        exit_price: float = exit_fill.fill_price
        pnl = (
            exit_price * position.qty
            - exit_fill.fees
            - position.entry_price * position.qty
        )
        self.cash += exit_price * position.qty - exit_fill.fees
        self.realized.append((closed_ts, pnl))
        trade = TradeRecord(
            symbol=self.symbol,
            side=Side.BUY,
            qty=position.qty,
            entry_fill=position.entry_fill,
            exit_fill=exit_fill,
            pnl=pnl,
        )
        self.trades.append(trade)
        return trade

    def register_cooldown(self, record: CooldownRecord) -> None:
        self.cooldowns.append(record)

    def daily_pnl(self, day: date) -> float:
        return sum(pnl for ts, pnl in self.realized if ts.date() == day)

    def weekly_pnl(self, day: date) -> float:
        monday = day - timedelta(days=day.weekday())
        return sum(pnl for ts, pnl in self.realized if ts.date() >= monday)


def _finite(value: object) -> float | None:
    """NaN/None → None (an absent layer), finite floats pass (C6)."""
    if value is None:
        return None
    number = float(value)  # type: ignore[arg-type]
    return number if math.isfinite(number) else None


def _session_ttl_bars(params: Params) -> int:
    """DAY-order TTL = one full session of execution-timeframe bars (§6.3).

    The live Marketable Limit is a DAY order: it dies at the close. The
    replay mirror bounds the order by the session length in bars, both
    read from params (R5): ``market.session`` times and the first
    ``strategy.execution_timeframes`` entry.
    """
    open_hh, open_mm = (int(p) for p in params.market.session.open.split(":"))
    close_hh, close_mm = (int(p) for p in params.market.session.close.split(":"))
    session_minutes = (close_hh * 60 + close_mm) - (open_hh * 60 + open_mm)
    if session_minutes <= 0:
        raise ValueError(
            f"market.session must be an intraday window, got "
            f"{params.market.session.open}..{params.market.session.close}"
        )
    timeframe = params.strategy.execution_timeframes[0]
    if not timeframe.endswith("m"):
        raise ValueError(f"unsupported execution timeframe {timeframe!r} — fail-closed")
    tf_minutes = int(timeframe[:-1])
    if tf_minutes < 1:
        raise ValueError(f"execution timeframe must be >= 1 minute, got {timeframe!r}")
    return max(1, session_minutes // tf_minutes)


def _primary_timeframe_delta(params: Params) -> timedelta:
    """Bar duration of the primary execution timeframe (engine clock)."""
    timeframe = params.strategy.execution_timeframes[0]
    if not timeframe.endswith("m"):
        raise ValueError(f"unsupported execution timeframe {timeframe!r} — fail-closed")
    tf_minutes = int(timeframe[:-1])
    if tf_minutes < 1:
        raise ValueError(f"execution timeframe must be >= 1 minute, got {timeframe!r}")
    return timedelta(minutes=tf_minutes)


def _flatten_minute_threshold(params: Params) -> int:
    """EOD flatten time (params.execution) as minutes since midnight ET."""
    et_time = params.execution.eod_flatten_time_et
    try:
        hh_s, mm_s = et_time.split(":")
        hh, mm = int(hh_s), int(mm_s)
    except ValueError as exc:
        raise ValueError(
            f"eod_flatten_time_et must be HH:MM, got {et_time!r} — fail-closed"
        ) from exc
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        raise ValueError(
            f"eod_flatten_time_et must be a valid HH:MM time, got {et_time!r}"
        )
    return hh * 60 + mm


def _eod_flatten_flags(bars: BarData, params: Params) -> tuple[bool, ...]:
    """Bar-level flags: flatten open lots at this bar's close (P1-5-R4).

    A bar is flagged when its CLOSE instant (open stamp + timeframe) is at
    or past ``eod_flatten_time_et`` ET, when it is the series' last bar, or
    when it is the session's last bar (the next bar opens on a different
    ET date — half-day safety; no overnight positions are ever allowed,
    §4.4 EOD Flat is mandatory in the live mandate).
    """
    zone = ZoneInfo("America/New_York")
    delta = _primary_timeframe_delta(params)
    threshold = _flatten_minute_threshold(params)
    open_et = [ts.astimezone(zone) for ts in bars.close_ts]
    close_et = [ts + delta for ts in open_et]
    minutes = [ts.hour * 60 + ts.minute for ts in close_et]
    close_dates = [ts.date() for ts in close_et]
    open_dates = [ts.date() for ts in open_et]
    flags = [
        minutes[i] >= threshold
        or i == len(bars.closes) - 1
        or close_dates[i] != open_dates[i + 1]
        for i in range(len(bars.closes))
    ]
    return tuple(flags)


def run_backtest(
    bars: BarData,
    params: Params,
    review: GateReviewRecord,
    *,
    adv_shares: float,
    eod_flatten: bool = True,
    smart_exit: bool = True,
) -> SimResult:
    """Replay one symbol bar-by-bar through the live pipeline (§6.2).

    Args:
        bars: The immutable OHLC/score series (one symbol per call; the
            cached dataset layer is single-symbol — multi-symbol replay is
            a later composition over per-symbol results).
        params: The validated params tree — every threshold comes from
            here through the live ``from_params`` builders (R5).
        review: The symbol's documented Shariah approval record (R8 —
            fail-closed mandatory: no replay without a human review row).
        adv_shares: The symbol's average daily volume in shares (the
            fills layer refuses below the §7.5 calibration floor).
        eod_flatten: Close every open lot at the ``eod_flatten_time_et``
            bar / session close (P1-5-R4 fidelity fix: the live mandate
            forbids overnight positions — default True mirrors live).
            ``False`` is reserved for fixtures that pin pre-fix walk
            artifacts or declared no-overnight investigations.
        smart_exit: Run the smart-exit sweep (default True — the legacy
            behaviour). ``False`` disables the sweep entirely (declared
            experiments such as H1 hold to the EOD flatten instead).

    Returns:
        :class:`SimResult` — decisions, trades, open positions, and the
        params fingerprint that governed the whole replay.

    Raises:
        ValueError: on a malformed series or any fail-closed precondition
            (the engine never replays incomprehensible input silently).
    """
    if len(bars.closes) < ATR14_PERIOD + 1:
        raise ValueError(
            f"replay needs >= {ATR14_PERIOD + 1} bars for a defined ATR14, "
            f"got {len(bars.closes)}"
        )

    # Composition time (R5): all stage configs built once from params.
    sizing_cfg = SizingConfig.from_params(params)
    limits = RiskLimits.from_params(params)
    heat_thresholds = HeatThresholds.from_params(params)
    cooldown_cfg = CooldownConfig.from_params(params)
    config = PipelineConfig(
        sizing=sizing_cfg,
        cooldown=cooldown_cfg,
        timeout_s=params.pipeline.risk_check_timeout_ms / 1000,
        shariah_screens=params.compliance.shariah_gate.static_screens,
    )
    fingerprint = params_fingerprint(params)
    ttl_bars = _session_ttl_bars(params)
    gap_cap_bps = float(params.risk.sizing.worst_case_buffer_bps)
    min_score = params.strategy.min_score

    atr_series = atr(bars.highs, bars.lows, bars.closes, ATR14_PERIOD)
    ledger = _Ledger(bars.symbol, params.mode.reference_equity)

    # ── Smart-exit feature series (P1-5-R2: the restored exit half) ──────
    # The exit rules consume the SAME live modules the strip builder uses
    # (C2): RSI(14), the params EMA pair, OBV classified against the
    # 20-bar VOLUME SMA (the legacy's VOL_SMA_20 semantics — documented
    # defect preserved verbatim), and the batched pattern scores.
    rsi_series = rsi(bars.closes, RSI14_PERIOD_EXIT)
    ema_fast = int(params.strategy.trend_filter.ema_fast)
    ema_slow = int(params.strategy.trend_filter.ema_slow)
    ema9_series = ema(bars.closes, ema_fast)
    ema21_series = ema(bars.closes, ema_slow)
    # The OBV layer needs per-bar volumes; without them the
    # volume-divergence signal stays inert at its declared default
    # ("increasing" — the legacy's own dominant reading).
    if bars.volumes:
        obv_series: pd.Series | None = cast("pd.Series", obv(bars.closes, bars.volumes))
        vol_frame = pd.Series(bars.volumes, dtype="float64")
        vol_mean = cast(
            "pd.Series",
            vol_frame.rolling(VOLUME_MA20_EXIT, min_periods=VOLUME_MA20_EXIT).mean(),
        )
        vol_sma20: pd.Series | None = cast("pd.Series", vol_mean.ffill())
    else:
        obv_series = None
        vol_sma20 = None
    pattern_batches = detect_patterns_batch(
        pd.DataFrame(
            {
                "open": pd.Series(bars.opens, dtype="float64"),
                "high": pd.Series(bars.highs, dtype="float64"),
                "low": pd.Series(bars.lows, dtype="float64"),
                "close": pd.Series(bars.closes, dtype="float64"),
            }
        ),
        params.strategy.execution_timeframes[0],
        PATTERN_LOOKBACK_EXIT,
    )
    smart_exit_cfg = LEGACY_SPEC
    exit_ttl_bars = ttl_bars

    # P1-5-R4: the live mandate forbids overnight positions — the replay
    # closes every open lot at the EOD flatten bar (or session close).
    flatten_flags = _eod_flatten_flags(bars, params) if eod_flatten else ()

    decisions: list[DecisionLogEntry] = []
    pending: list[PendingRow] = []  # the simulated pending_entries book
    pending_signal_index: dict[str, int] = {}  # row id -> signal bar index
    pending_exits: dict[Position, FillRecord] = {}  # working close orders

    def _read_review() -> GateReviewRecord | None:
        return review

    def _read_cooldowns() -> Sequence[CooldownRecord]:
        return ledger.cooldowns

    for i in range(ATR14_PERIOD, len(bars.closes)):
        ts = bars.close_ts[i]

        # ── 0. Working smart-exit orders (P1-5-R2: the restored exit half) ─
        # A decision at bar p placed a marketable-limit SELL working from
        # p+1 with the entry DAY-TTL; its stop is SUSPENDED while the close
        # works (the legacy close replaces the position's resting bracket).
        # The fill function already resolved WHERE the order ends up — the
        # ledger closes the lot exactly on its recorded fill bar, or drops
        # the pending mark on the cancellation bar (the lot then returns to
        # its stop AND to future smart-exit sweeps, like the legacy's
        # per-cycle re-evaluation).
        for position, exit_fill in list(pending_exits.items()):
            if exit_fill.status is FillStatus.FILLED and exit_fill.bar_index == i:
                pending_exits.pop(position)
                trade = ledger.close_position(exit_fill, ts, position)
                ledger.register_cooldown(
                    CooldownRecord(
                        symbol=bars.symbol,
                        trade_id=f"{bars.symbol}:{trade.entry_fill.bar_index}",
                        cooldown_until=ts
                        + timedelta(hours=cooldown_cfg.hours_after_trade_close),
                    )
                )
            elif (
                exit_fill.status is FillStatus.CANCELLED_UNTOUCHED
                and exit_fill.bar_index <= i
            ):
                pending_exits.pop(position)

        # ── 1. Stop management first inside the bar (§6.3: stop-market) ──
        for position in list(ledger.positions):
            if position in pending_exits:
                continue  # the close order replaced the resting bracket
            if i <= position.entry_bar_index:
                continue  # the stop arms the bar after the entry fill bar
            if bars.lows[i] <= position.stop_price:
                exit_fill = fill_stop(
                    symbol=bars.symbol,
                    side=Side.SELL,  # a long exits on a SELL (fills contract)
                    trigger_bar_index=i,
                    bars_open=list(bars.opens),
                    bars_high=list(bars.highs),
                    bars_low=list(bars.lows),
                    stop_price=position.stop_price,
                    slippage_model=params.costs.slippage,
                    order_shares=position.qty,
                    adv_shares=adv_shares,
                    fees=params.costs.sell_fees,
                    gap_cap_bps=gap_cap_bps,
                )
                trade = ledger.close_position(exit_fill, ts, position)
                ledger.register_cooldown(
                    CooldownRecord(
                        symbol=bars.symbol,
                        trade_id=f"{bars.symbol}:{trade.entry_fill.bar_index}",
                        cooldown_until=ts
                        + timedelta(hours=cooldown_cfg.hours_after_trade_close),
                    )
                )

        # ── 1b. EOD flatten (P1-5-R4: live mandate — no overnight) ────────
        # The session's first bar whose close reaches ``eod_flatten_time_et``
        # (or the session's last bar) closes every active lot at the bar
        # close with the conservative fill ruler. A working smart-exit close
        # for the same lot is cancelled — the flatten replaces it. The fill
        # books through the same ledger + cooldown path as every other exit.
        if eod_flatten and flatten_flags[i]:
            for position in list(ledger.positions):
                if position.entry_bar_index > i:
                    continue  # fill resolves on a later bar — not yet active
                pending_exits.pop(position, None)
                eod_exit_fill = fill_eod_close(
                    symbol=bars.symbol,
                    side=Side.SELL,
                    bar_index=i,
                    bar_close=bars.closes[i],
                    slippage_model=params.costs.slippage,
                    max_entry_slippage_bps=params.execution.max_entry_slippage_bps,
                    order_shares=position.qty,
                    adv_shares=adv_shares,
                    fees=params.costs.sell_fees,
                )
                trade = ledger.close_position(eod_exit_fill, ts, position)
                ledger.register_cooldown(
                    CooldownRecord(
                        symbol=bars.symbol,
                        trade_id=f"{bars.symbol}:{trade.entry_fill.bar_index}",
                        cooldown_until=ts
                        + timedelta(hours=cooldown_cfg.hours_after_trade_close),
                    )
                )

        # ── 2. Pending book upkeep (simulated pending_entries lifecycle) ──
        # Expiry: the pure kernel skips expired rows; the live caller clears
        # them — the engine mirrors that lazily, on every bar.
        pending = [
            row for row in pending if row.expires_at is None or ts <= row.expires_at
        ]
        # Confirmation: ONLY the live §17-2 predicate (closed bar strictly
        # after the signal bar, in the signal direction) may flip a row.
        for idx, row in enumerate(pending):
            if row.confirmed:
                continue
            sig_i = pending_signal_index[row.id]
            if is_candle_confirmed(
                row.side,
                bars.closes[sig_i],
                ClosedBar(close_ts=ts, close=bars.closes[i]),
                bars.close_ts[sig_i],
            ):
                pending[idx] = replace(row, confirmed=True)

        # ── 3. Per-bar portfolio context (live kernels — engine inputs) ──
        atr14 = float(atr_series.iloc[i])
        if not math.isfinite(atr14):  # unreachable after the warmup guard
            raise ValueError(f"ATR14 undefined at bar {i} — fail-closed")
        equity = ledger.equity(bars.closes[i])
        _, heat_level = measure_portfolio_heat(
            [
                OpenPositionRisk(
                    symbol=p.symbol,
                    quantity=p.qty,
                    entry_price=p.entry_price,
                    stop_price=p.stop_price,
                    side=PositionSide.BUY,
                )
                for p in ledger.positions
            ],
            equity,
            heat_thresholds,
        )
        halts = evaluate_halts(
            ledger.daily_pnl(ts.date()),
            ledger.weekly_pnl(ts.date()),
            equity,
            limits,
        )

        # ── 4. THE Golden-Rule call: the live seven-stage pipeline ───────
        # Every bar, every stage, no pre-filtering: the score gate, the
        # Shariah gate, the cooldown gate and sizing all decide themselves.
        outcome = run_pipeline(
            PipelineInputs(
                symbol=bars.symbol,
                side=Side.BUY,
                combined_score=bars.scores[i],
                effective_threshold=min_score,
                patterns=list(bars.patterns(i)),
                mtf_aligned=bars.mtf_aligned,
                current_price=bars.closes[i],
                support_levels=(),
                resistance_levels=(),
                confirmation_names=list(params.strategy.confirmation_patterns),
                sr_proximity_pct=SR_PROXIMITY_PCT_DEFAULT,
                strong_score_margin=STRONG_SCORE_MARGIN_DEFAULT,
                expiry_minutes=PENDING_EXPIRY_MINUTES_DEFAULT,
                pending_rows=list(pending),
                now=ts,
                equity=equity,
                atr14=atr14,
                spread=bars.closes[i] * params.costs.slippage.base_spread_bps / _BPS,
            ),
            config,
            PipelineAdapters(
                read_review=_read_review,
                read_cooldown_records=_read_cooldowns,
                is_trading_halted=halts is not HaltLevel.NONE,
            ),
        )

        # ── 5. The append-only decision row (§6.2 item 4) ────────────────
        decisions.append(
            DecisionLogEntry(
                bar_index=i,
                close_ts=ts,
                symbol=bars.symbol,
                side=Side.BUY,
                combined_score=bars.scores[i],
                signal=outcome.final_signal.value,
                stopped_at=outcome.stopped_at.value,
                stage_reasons=dict(outcome.stage_reasons),
                params_fingerprint=fingerprint,
                intended_qty=outcome.intended_qty,
                intended_notional=outcome.intended_notional,
                heat_level=heat_level.value,
            )
        )

        # ── 6. Route the outcome (execution via live fills ONLY) ─────────
        clear_id = (
            outcome.engine_decision.pending_to_clear_id
            if outcome.engine_decision is not None
            else None
        )

        if outcome.final_signal is StrategySignal.WAIT:
            row = PendingRow(
                id=f"{bars.symbol}:{i}",
                symbol=bars.symbol,
                side=Side.BUY,
                confirmed=False,
                created_at=ts,
                expires_at=ts + timedelta(minutes=PENDING_EXPIRY_MINUTES_DEFAULT),
            )
            pending.append(row)
            pending_signal_index[row.id] = i
        elif (
            outcome.final_signal is StrategySignal.ENTER
            and outcome.stopped_at is PipelineStage.JOURNAL
            and outcome.sizing_decision is not None
        ):
            # Engine-domain guard AFTER the kernel verdict: the per-candidate
            # pipeline cannot see the portfolio, so the concurrency cap is
            # applied here — by CALLING the live kernel, never re-deriving.
            concurrency = check_concurrent_positions(ledger.open_count(), limits)
            if not concurrency.allowed:
                decisions[-1] = replace(
                    decisions[-1],
                    stopped_at=_STOP_CONCURRENCY,
                    stage_reasons={
                        **dict(outcome.stage_reasons),
                        "engine": concurrency.reason,
                    },
                )
            else:
                sizing = outcome.sizing_decision
                fill = fill_marketable_limit(
                    symbol=bars.symbol,
                    side=Side.BUY,
                    signal_close_index=i,
                    bars_close=list(bars.closes),
                    bars_high=list(bars.highs),
                    bars_low=list(bars.lows),
                    slippage_model=params.costs.slippage,
                    max_entry_slippage_bps=params.execution.max_entry_slippage_bps,
                    order_shares=sizing.qty_final,
                    adv_shares=adv_shares,
                    ttl_bars=ttl_bars,
                )
                if fill.status == FillStatus.FILLED and fill.fill_price is not None:
                    ledger.open_position(
                        fill,
                        sizing.qty_final,
                        fill.fill_price - sizing.stop_dist,
                        fill.bar_index,
                        bars.close_ts[fill.bar_index],
                    )

        # The confirmed row is consumed exactly like the live caller clears
        # pending_entries after its ENTER was acted upon (§17-1 lifecycle).
        if clear_id is not None:
            pending = [row for row in pending if row.id != clear_id]
            pending_signal_index.pop(clear_id, None)

        # ── 7. Smart-exit sweep at the bar close (P1-5-R2) ────────────────
        # Skipped entirely when ``smart_exit`` is off: declared experiments
        # (e.g. H1) disable the sweep and let the stop / EOD flatten own
        # every exit — see run_backtest's docstring.
        if not smart_exit:
            continue
        # The legacy swept open positions every cycle with the SAME rules
        # (agents/risk_management/smart_exit.py): the profit gate first,
        # then the six-signal score. exit_now places a marketable-limit
        # SELL working from the next bar (the §6.3 next-bar timing, the
        # same tested fill path as entries, sell-side fees itemised);
        # reduce is advisory-only in the legacy (nothing dispatches) so
        # the replay holds. Replay-neutral substitutions per the P1-5 §8
        # declared policy: sentiment "neutral", S/R levels absent.
        obv_now = _finite(obv_series.iloc[i]) if obv_series is not None else None
        vol_ma_now = _finite(vol_sma20.iloc[i]) if vol_sma20 is not None else None
        volume_trend = (
            classify_volume_trend(obv_now, vol_ma_now, VOLUME_TREND_BAND_PCT)
            if obv_now is not None and vol_ma_now is not None
            else "flat"
        )
        pattern_score_i = score_patterns(pattern_batches[i]).pattern_score
        rsi_now = _finite(rsi_series.iloc[i])
        ema9_now = _finite(ema9_series.iloc[i])
        ema21_now = _finite(ema21_series.iloc[i])
        for position in list(ledger.positions):
            if position in pending_exits:
                continue  # a close order already works for this lot
            decision = evaluate_smart_exit_decision(
                SmartExitInputs(
                    direction="buy",
                    entry_price=position.entry_price,
                    current_price=bars.closes[i],
                    pattern_score=pattern_score_i,
                    rsi=rsi_now,
                    ema9=ema9_now,
                    ema21=ema21_now,
                    sentiment="neutral",
                    volume_trend=volume_trend,
                    resistance_levels=(),
                    support_levels=(),
                ),
                smart_exit_cfg,
            )
            if decision.recommendation != "exit_now":
                continue
            exit_fill = fill_marketable_limit(
                symbol=bars.symbol,
                side=Side.SELL,
                signal_close_index=i,
                bars_close=list(bars.closes),
                bars_high=list(bars.highs),
                bars_low=list(bars.lows),
                slippage_model=params.costs.slippage,
                max_entry_slippage_bps=params.execution.max_entry_slippage_bps,
                order_shares=position.qty,
                adv_shares=adv_shares,
                ttl_bars=exit_ttl_bars,
                fees=params.costs.sell_fees,
            )
            pending_exits[position] = exit_fill

    return SimResult(
        symbol=bars.symbol,
        bars=len(bars.closes),
        params_fingerprint=fingerprint,
        decisions=tuple(decisions),
        trades=tuple(ledger.trades),
        open_positions=tuple(ledger.positions),
        final_equity=ledger.equity(bars.closes[-1]),
    )
