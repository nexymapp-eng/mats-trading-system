"""EXP-005 — the H2 washout-first-of-day hypothesis (P1-5-R3 cycle, day 2).

Branch A of the frozen repair-cycle charter after H1/EXP-004 died at the
IS gate (PF 0.5052, DSR ~0, 5601 trades => rejected). H2 re-measures a
STRUCTURAL entry redesign on the same IS window (2022-01..2025-06, the 8
§7.5 symbols, ~42 months) through the live engine (golden rule C2), then
verdicts with the frozen IS gate (PF >= 1.3, DSR >= 0.95, trades >= 181
— the numbers live only in ``backtester/cycle_gates.py``).

H2: entry = the FIRST washout signal of the session — RSI(14) < 40 AND
volume above 1.5x its time-of-day expectation (mean of the same ET 5m
clock slot over the prior up-to-20 sessions, strictly prior) — signal
bars 09:45-14:30 ET only; hold to the close; mandatory EOD flatten
15:45 ET; smart-exit DISABLED; stop floor 1.5% via the experiment-only
frozen params file ``docs/agent-artifacts/P1-5-R3/EXP-005-params.json``
(the repo params.yaml is untouched).

Fingerprint discipline (owner order, 2026-10-18): the `params_fingerprint`
is ALWAYS computed by this runner from the frozen H2 params file and is
never accepted from the command line (``main()`` refuses any
``--params-fingerprint`` token); the record step replays the
compute-output JSON under the recorded declaration only.

Coverage (declared): `params_fingerprint` hashes the validated Params
model of the frozen file only; the ``h2_policy`` block is descriptive
metadata and is NOT part of the fingerprint — the entry rule is pinned by
the H2 code commit (the WASHOUT_* constants in
``backtester/policies.py``), and the declaration says so explicitly.
Code provenance resolves per path (``git log -1 -- <path>``) — never
positional revs, which shift under new commits.

DSR recipe (verbatim EXP-001/H1 discipline): candidate series = pooled
equity per-step returns (per-trade units via ``sharpe_ratio``); SR0
dispersion = the recorded trials + the candidate's own; N = 6
mechanically (N0 = 4 at freeze + EXP-004 + this run); degenerate series
(< 2 trades) fail closed as NaN.

Pooling (EXP-001 composition): all per-symbol trade streams pooled
chronologically by exit bar onto ONE curve; base = combined book
reference_equity x n_symbols (8 x $1,000 = $8,000); periods_per_year =
empirical trade frequency.

Execution fidelity (declared): ``eod_flatten=True`` (EOD fill at the
15:45 ET bar close minus the 15bps cap); ``smart_exit=False``; stop
floor 0.015; entry fills at the marketable-limit cap (close +15bps);
sell fees on the exit leg. Review scope: research-scope review record
only (offline replay).
"""

from __future__ import annotations

import json
import math
import subprocess
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from zoneinfo import ZoneInfo

from core.compliance.gate import REVIEW_APPROVED, GateReviewRecord
from core.config.params import Params, load_params, params_fingerprint

from backtester.cycle_gates import IS_MIN_TRADES, IS_MONTHLY_TRADES_MIN, is_gate
from backtester.data.cache import BarsCache
from backtester.data.score_strip import build_score_strip
from backtester.dsr import deflated_sharpe_ratio, sharpe_ratio, trade_unit_sharpe
from backtester.engine import run_backtest
from backtester.experiments import ExperimentDeclaration, ExperimentResult
from backtester.policies import (
    DIP_SCORE_TRIGGER,
    WASHOUT_NON_TRIGGER_SCORE,
    WASHOUT_RSI_MAX,
    WASHOUT_RSI_PERIOD,
    WASHOUT_SCORE_TRIGGER,
    WASHOUT_VOLUME_RATIO,
    WASHOUT_VOLUME_SESSIONS,
    WASHOUT_WINDOW_END_MINUTES,
    WASHOUT_WINDOW_START_MINUTES,
    dip_first_of_day_scores,
    washout_first_of_day_scores,
    washout_signals,
)
from backtester.report import (
    ExperimentInput,
    TradeSummary,
    _equity_returns,
    build_experiment_report,
    experiment_metrics,
)
from backtester.run_is_experiment import (
    IS_WINDOW_END,
    IS_WINDOW_START,
    _pooled_equity,
    is_symbols,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

__all__ = ["H2_EXPERIMENT_ID", "H2_STOP_FLOOR", "run_h2"]

H2_EXPERIMENT_ID = "EXP-005"
H2_STOP_FLOOR = 0.015

#: Mechanical DSR N for this run: N0 = 4 at freeze + EXP-004 + EXP-005.
H2_N_TRIALS = 6

#: Self-check: the fingerprint recorded with the H1/EXP-004 declaration —
#: reconstructed here from the repo params + the stop-floor-only chain.
_H1_PARAMS_FINGERPRINT = (
    "96509c9822c930babedea3d8efdd200b7524c0bc0bcbe20a9a28c09cf837e74f"
)

_RECORDED_TRIALS: tuple[tuple[str, float, int], ...] = (
    ("EXP-001", -13.320461530563001, 4170),
    ("EXP-002", -28.703380102044424, 2282),
    ("EXP-003", -6.789628609117399, 4410),
    ("EXP-004", -9.968385969984125, 5601),
)

_REVIEW_SOURCE_URL = (
    "backtest://EXP-005/research-scope-assumption — offline replay only; "
    "human shariah licensing (E-C) remains mandatory before any paper "
    "trading (plan R8/§7.5)"
)

_ROOT = Path(__file__).resolve().parents[1]
_ARTIFACT_DIR = _ROOT / "docs" / "agent-artifacts" / "P1-5-R3"
H2_FROZEN_PARAMS_PATH = _ARTIFACT_DIR / "EXP-005-params.json"
H2_SIGNAL_COUNTS_PATH = _ARTIFACT_DIR / "EXP-005-signal-counts.json"

_NY = ZoneInfo("America/New_York")

_NOTES = (
    "EXP-005 (P1-5-R3 repair cycle, day 2, branch A): the H2 "
    "washout-first-of-day policy — the first in-window bar of each ET "
    "session with RSI(14) < 40 and volume above 1.5x its time-of-day "
    "expectation (mean of the same ET 5m clock slot over the prior "
    "up-to-20 sessions, strictly prior — no look-ahead) — signal bars "
    "09:45-14:30 ET only, hold to the close, mandatory EOD flatten "
    "15:45 ET, smart-exit disabled, stop floor 1.5% via the frozen "
    "experiment-only params file (EXP-005-params.json; repo params.yaml "
    "untouched). Mechanism (declared before the run): a same-clock-slot "
    "volume climax while deeply oversold marks forced-seller exhaustion, "
    "so the rest of the session is expected to rebound. Required "
    "condition (redefined explicitly): a positive net expectation after "
    "cost — the central declared case is +21bps net after the worst-case "
    "fill booking (entry at the cap, EOD exit at the cap) and sell-side "
    "fees; the $0.34 ~ 12bps R1-measured round-trip line is context, not "
    "double-counted (the withdrawn 38bps gross-move phrasing mixed "
    "conventions; the full prediction lives in the declaration's "
    "hypothesis field). Pre-declared prediction (summary): win rate 55%, "
    "average winner +75bps, average loser -45bps (net of fills and fees), "
    "n = 3528 counted selections over the IS window (count-signals "
    "pass: 27641 raw hits, 20404 in-window, 84.09/month pooled against "
    "the 4.3/month gate floor) -> PF range ~ 1.2-2.5, central ~2.0 "
    "(0.55 x 75 / (0.45 x 45) ~ 2.04; edge case 50%/1.2 -> 1.20); "
    "declared P(PF >= 1.3) ~ 70%. "
    "Context: H1 measured 33.5% win / ~1.0 ratio (PF 0.51) vs H2's "
    "declared 55% / 1.67. H2 is NOT H1 plus a filter (charter §7 "
    "exclusion item 7) but a DIFFERENT ENTRY EVENT (حدث دخول مختلف): H1 "
    "required a trend-confirmed fresh dip onset (MACD hist<0 & EMA9<EMA21) "
    "while H2 requires a session volume climax with deep oversold RSI and "
    "no trend confirmation — the day-level intersection with H1 is 3168 "
    "of 3528 H2 days (~90%) but the exact entry-bar intersection is only "
    "265 of 3528 (7.5%). Verdict by the "
    "frozen IS gate (PF >= 1.3, DSR >= 0.95 with N=6 mechanical, trades "
    ">= 181); the run measures, it does not tune."
)


def _with_stop_floor(params: Params) -> Params:
    """Repo params + the declared stop floor only (no meta change).

    This is the exact chain that reproduces the recorded H1/EXP-004
    experiment params, used to self-check the recorded fingerprint.
    """
    sizing = params.risk.sizing.model_copy(
        update={"min_stop_pct_of_price": H2_STOP_FLOOR}
    )
    risk = params.risk.model_copy(update={"sizing": sizing})
    return params.model_copy(update={"risk": risk})


_H2_META_REASON = (
    "P1-5-R3 repair cycle day 2 (EXP-005, branch A): experiment-only H2 "
    "params — risk.sizing.min_stop_pct_of_price 0.004->0.015 plus this "
    "attribution; entry = declared washout-first-of-day policy; repo "
    "params.yaml untouched"
)


def _h2_params(params: Params) -> Params:
    """The frozen H2 experiment params: declared stop floor + attribution."""
    meta = params.meta.model_copy(
        update={"changed_by": "agent:P1-5-R4", "change_reason": _H2_META_REASON}
    )
    return _with_stop_floor(params).model_copy(update={"meta": meta})


def _h2_policy_spec(params: Params) -> dict[str, object]:
    """The frozen H2 policy spec (declared before any run — charter §8).

    Threshold values are read from the WASHOUT_* module constants at
    write time, so the frozen entry_policy block always mirrors the
    executable code; the timeframe is resolved from the frozen params.
    """
    return {
        "entry_policy": {
            "name": "washout-first-of-day",
            "rule": (
                f"first in-window bar per ET session with RSI("
                f"{WASHOUT_RSI_PERIOD}) < {WASHOUT_RSI_MAX} and volume > "
                f"{WASHOUT_VOLUME_RATIO}x its time-of-day expected volume"
            ),
            "rsi_period": WASHOUT_RSI_PERIOD,
            "rsi_max": WASHOUT_RSI_MAX,
            "volume_ratio_min": WASHOUT_VOLUME_RATIO,
            "volume_sessions_window": WASHOUT_VOLUME_SESSIONS,
            "volume_expectation": (
                "mean of the same ET clock-slot volume over the prior "
                "up-to-20 sessions — strictly prior; fewer than 20 priors "
                "use the observations that exist; the first observation of "
                "a slot never signals"
            ),
            "timeframe": params.strategy.execution_timeframes[0],
            "window_start_et": (
                f"{WASHOUT_WINDOW_START_MINUTES // 60:02d}:"
                f"{WASHOUT_WINDOW_START_MINUTES % 60:02d}"
            ),
            "window_end_et": (
                f"{WASHOUT_WINDOW_END_MINUTES // 60:02d}:"
                f"{WASHOUT_WINDOW_END_MINUTES % 60:02d}"
            ),
            "selection": "first signal bar per ET session",
            "execution_timing": (
                "order effective from the bar AFTER the signal bar (no "
                "same-bar fill); marketable limit at the signal-bar close "
                "worsened by execution.max_entry_slippage_bps"
            ),
            "score_trigger": WASHOUT_SCORE_TRIGGER,
            "non_trigger_score": WASHOUT_NON_TRIGGER_SCORE,
        },
        "exit_stack": {
            "eod_flatten": "15:45 ET (live no-overnight mandate)",
            "smart_exit": False,
            "stop_floor_min_stop_pct_of_price": H2_STOP_FLOOR,
        },
    }


def _write_frozen_file() -> None:
    """Write the frozen EXP-005 params file (params + spec + provenance)."""
    base = load_params()
    h2 = _h2_params(base)
    wrapper: dict[str, object] = {
        "experiment_id": H2_EXPERIMENT_ID,
        "frozen_by": "backtester/run_h2_experiment.py fingerprint",
        "params": h2.model_dump(mode="json"),
        "h2_policy": _h2_policy_spec(h2),
        "provenance": {
            "base_fingerprint": params_fingerprint(base),
            "h1_fingerprint_reconstructed": params_fingerprint(_with_stop_floor(base)),
            "h1_fingerprint_recorded": _H1_PARAMS_FINGERPRINT,
            "note": (
                "H2 params = repo params.yaml + declared stop floor 0.015 + "
                "H2 meta attribution; every other value is the frozen repo "
                "value. The H2 params_fingerprint is deliberately NOT stored "
                "here — it is always recomputed by the runner from this file."
            ),
        },
    }
    H2_FROZEN_PARAMS_PATH.parent.mkdir(parents=True, exist_ok=True)
    H2_FROZEN_PARAMS_PATH.write_text(
        json.dumps(wrapper, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _load_frozen() -> tuple[Params, dict[str, Any]]:
    """Reload and re-validate the frozen H2 params file (fail-closed)."""
    if not H2_FROZEN_PARAMS_PATH.is_file():
        _write_frozen_file()
    raw: Any = json.loads(H2_FROZEN_PARAMS_PATH.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or "params" not in raw:
        raise ValueError("frozen H2 params file is malformed — fail-closed")
    return Params.model_validate(raw["params"]), raw


def _flatten(node: object, prefix: str = "") -> dict[str, object]:
    """Flatten a JSON-ish tree into {dotted.path: scalar} pairs."""
    if isinstance(node, dict):
        flat: dict[str, object] = {}
        for key, value in node.items():
            child = f"{prefix}.{key}" if prefix else str(key)
            flat.update(_flatten(value, child))
        return flat
    return {prefix: node}


def _value_diff(base: dict[str, object], target: dict[str, object]) -> list[str]:
    """Dotted paths whose scalar values differ between two param dumps."""
    flat_base = _flatten(base)
    flat_target = _flatten(target)
    return sorted(
        path
        for path in set(flat_base) | set(flat_target)
        if flat_base.get(path) != flat_target.get(path)
    )


def _research_scope_review() -> GateReviewRecord:
    """Declared review scope: offline replay only (same as EXP-001..004)."""
    return GateReviewRecord(
        status=REVIEW_APPROVED,
        next_review_due=cast("date", IS_WINDOW_END.date()),
        source_url=_REVIEW_SOURCE_URL,
    )


def _finite_or_none(value: float) -> float | None:
    return float(value) if math.isfinite(value) else None


def _trial_trade_sharpes(years: float, own_sr: float) -> tuple[float, ...]:
    """Recorded trials (per-trade units) + the candidate's own Sharpe."""
    recorded = tuple(
        trade_unit_sharpe(sharpe, years, trades)
        for _, sharpe, trades in _RECORDED_TRIALS
    )
    return (*recorded, own_sr)


def _fingerprint() -> int:
    """Order 1: compute and print the H2 fingerprint from the frozen file.

    Refuses (exit 2) if the H1 reconstruction does not reproduce the
    recorded EXP-004 fingerprint, or if the H2 fingerprint collides with
    base/H1. No hand-typed value is ever accepted — everything is derived
    from the files and the declared constants.
    """
    from backtester.experiments import _emit

    base = load_params()
    base_fp = params_fingerprint(base)
    h1_fp = params_fingerprint(_with_stop_floor(base))
    if h1_fp != _H1_PARAMS_FINGERPRINT:
        _emit(
            "fingerprint_refused",
            reason="h1_reconstruction_mismatch",
            h1_reconstructed=h1_fp,
            h1_recorded=_H1_PARAMS_FINGERPRINT,
        )
        return 2

    h2, _raw = _load_frozen()
    h2_fp = params_fingerprint(h2)
    if h2_fp in (base_fp, h1_fp):
        _emit("fingerprint_refused", reason="h2_not_distinct", h2=h2_fp)
        return 2

    diff = _value_diff(base.model_dump(mode="json"), h2.model_dump(mode="json"))
    print(f"base (repo params.yaml)              : {base_fp}")
    print(
        f"H1 reconstruction (stop floor only)  : {h1_fp}"
        f"  == recorded {_H1_PARAMS_FINGERPRINT[:12]}..."
    )
    print(f"H2 (frozen EXP-005 file)             : {h2_fp}")
    print(f"H2 != H1 : {h2_fp != h1_fp}")
    print("value diff vs repo params.yaml:")
    for path in diff:
        print(f"  {path}")
    _emit(
        "h2_fingerprint",
        experiment_id=H2_EXPERIMENT_ID,
        base=base_fp,
        h1_reconstructed=h1_fp,
        h2=h2_fp,
        distinct_from_h1=h2_fp != h1_fp,
        value_diff=diff,
        frozen_file=H2_FROZEN_PARAMS_PATH.relative_to(_ROOT).as_posix(),
    )
    return 0


def _count_signals() -> int:
    """Order 2: IS-window signal counts — no PnL, no engine call.

    Counts the declared H2 rule bar-by-bar on the same frozen IS tape the
    experiment will use: raw rule hits, in-window hits, first-in-window
    selections per ET session (the scored entries), the implied monthly
    frequency, and the overlap with H1 selections (charter §7 exclusion
    item 7 evidence). Writes EXP-005-signal-counts.json.
    """
    from backtester.experiments import _emit

    params, _raw = _load_frozen()
    cache = BarsCache()
    symbols = is_symbols(cache)
    months = ((IS_WINDOW_END - IS_WINDOW_START).days / 365.25) * 12.0

    rows: dict[str, dict[str, object]] = {}
    pooled_hits = 0
    pooled_in_window = 0
    pooled_selected = 0
    h2_days: set[tuple[str, str]] = set()
    h1_days: set[tuple[str, str]] = set()
    shared_bars = 0

    print(
        f"{'symbol':<7} {'bars':>7} {'hits':>6} {'in_win':>7} {'sel':>5} "
        f"{'sel/mo':>7} {'h1_days':>8} {'shared':>7} {'h2only':>7}"
    )
    for symbol in symbols:
        strip = build_score_strip(
            symbol,
            params,
            window_start=IS_WINDOW_START,
            window_end=IS_WINDOW_END,
            cache=cache,
        )
        signals = washout_signals(
            strip.bars.close_ts, strip.bars.closes, strip.bars.volumes
        )
        h1_scores = dip_first_of_day_scores(strip.bars.close_ts, strip.bars.closes)
        days = [ts.astimezone(_NY).date().isoformat() for ts in strip.bars.close_ts]
        hits = sum(signals.rule_hits)
        in_window = sum(signals.in_window)
        selected = sum(signals.selected)
        symbol_days = {days[i] for i, sel in enumerate(signals.selected) if sel}
        symbol_h1_days = {
            days[i] for i, score in enumerate(h1_scores) if score == DIP_SCORE_TRIGGER
        }
        symbol_shared_bars = sum(
            1
            for sel, score in zip(signals.selected, h1_scores, strict=True)
            if sel and score == DIP_SCORE_TRIGGER
        )
        rows[symbol] = {
            "bars": len(strip.bars.close_ts),
            "rule_hits": hits,
            "hits_in_window": in_window,
            "selected": selected,
            "selected_days": len(symbol_days),
            "h1_selected_days": len(symbol_h1_days),
            "shared_days": len(symbol_days & symbol_h1_days),
            "h2_only_days": len(symbol_days - symbol_h1_days),
            "shared_bars": symbol_shared_bars,
            "trades_per_month": selected / months,
        }
        pooled_hits += hits
        pooled_in_window += in_window
        pooled_selected += selected
        shared_bars += symbol_shared_bars
        h2_days |= {(symbol, day) for day in symbol_days}
        h1_days |= {(symbol, day) for day in symbol_h1_days}
        print(
            f"{symbol:<7} {len(strip.bars.close_ts):>7} {hits:>6} "
            f"{in_window:>7} {selected:>5} {selected / months:>7.2f} "
            f"{len(symbol_h1_days):>8} {len(symbol_days & symbol_h1_days):>7} "
            f"{len(symbol_days - symbol_h1_days):>7}"
        )

    payload: dict[str, object] = {
        "experiment_id": H2_EXPERIMENT_ID,
        "window": {
            "start": str(IS_WINDOW_START),
            "end_exclusive": str(IS_WINDOW_END),
            "months": months,
        },
        "symbols": rows,
        "pooled": {
            "rule_hits": pooled_hits,
            "hits_in_window": pooled_in_window,
            "selected": pooled_selected,
            "months": months,
            "trades_per_month": pooled_selected / months,
            "gate_floor_per_month": IS_MONTHLY_TRADES_MIN,
            "gate_floor_trades": IS_MIN_TRADES,
        },
        "overlap_vs_h1": {
            "h2_selected_days": len(h2_days),
            "h1_selected_days": len(h1_days),
            "shared_days": len(h2_days & h1_days),
            "h2_only_days": len(h2_days - h1_days),
            "shared_bars": shared_bars,
        },
        "note": (
            "signal-count pass only — no PnL, no engine call; counted by "
            "backtester/run_h2_experiment.py count-signals on the frozen "
            "IS tape"
        ),
    }
    H2_SIGNAL_COUNTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    H2_SIGNAL_COUNTS_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        f"pooled: hits={pooled_hits} in_window={pooled_in_window} "
        f"selected={pooled_selected} over {months:.2f} months -> "
        f"{pooled_selected / months:.2f}/month "
        f"(gate floor {IS_MONTHLY_TRADES_MIN}/month = {IS_MIN_TRADES} trades)"
    )
    print(
        f"overlap vs H1: shared_days={len(h2_days & h1_days)} of "
        f"h2_days={len(h2_days)} / h1_days={len(h1_days)}; "
        f"shared_bars={shared_bars}"
    )
    _emit(
        "h2_signal_counts",
        experiment_id=H2_EXPERIMENT_ID,
        selected=pooled_selected,
        trades_per_month=pooled_selected / months,
        artifact=H2_SIGNAL_COUNTS_PATH.relative_to(_ROOT).as_posix(),
    )
    return 0


def run_h2(declaration: ExperimentDeclaration) -> ExperimentResult:
    """The H2/EXP-005 run: frozen params + live engine + frozen IS gate."""
    params, _raw = _load_frozen()
    fingerprint = params_fingerprint(params)
    if fingerprint != declaration.params_fingerprint:
        raise ValueError(
            "frozen H2 params fingerprint differs from the declared one — "
            "the run would not be the declared experiment (fail-closed)"
        )

    cache = BarsCache()
    review = _research_scope_review()
    adv_scenario = float(params.costs.slippage.adv_min_shares)
    window_days = (IS_WINDOW_END - IS_WINDOW_START).days
    years = window_days / 365.25

    per_symbol: dict[str, dict[str, object]] = {}
    timed_trades: list[tuple[datetime, TradeSummary]] = []
    selected_signals = 0
    for symbol in is_symbols(cache):
        strip = build_score_strip(
            symbol,
            params,
            window_start=IS_WINDOW_START,
            window_end=IS_WINDOW_END,
            cache=cache,
        )
        policy_scores = washout_first_of_day_scores(
            strip.bars.close_ts, strip.bars.closes, strip.bars.volumes
        )
        bars = replace(strip.bars, scores=policy_scores)
        result = run_backtest(
            bars,
            params,
            review,
            adv_shares=adv_scenario,
            eod_flatten=True,
            smart_exit=False,
        )
        selected_signals += sum(
            1 for score in policy_scores if score == WASHOUT_SCORE_TRIGGER
        )
        for trade in result.trades:
            exit_ts = bars.close_ts[trade.exit_fill.bar_index]
            summary = TradeSummary(
                symbol=trade.symbol,
                qty=trade.qty,
                entry_price=trade.entry_fill.fill_price or 0.0,
                exit_price=trade.exit_fill.fill_price or 0.0,
                pnl=trade.pnl,
                slippage_bps=(
                    trade.entry_fill.estimated_slippage_bps
                    + trade.exit_fill.estimated_slippage_bps
                ),
                fees=trade.entry_fill.fees + trade.exit_fill.fees,
            )
            timed_trades.append((exit_ts, summary))
        per_symbol[symbol] = {
            "bars": len(bars.close_ts),
            "trades": len(result.trades),
            "open_positions": len(result.open_positions),
            "final_equity": result.final_equity,
            "iex_adv_mean_shares": strip.adv_shares,
        }

    timed_trades.sort(key=lambda item: item[0])
    trades = tuple(summary for _, summary in timed_trades)
    pnls = [trade.pnl for trade in trades]

    pool_base = params.mode.reference_equity * max(len(per_symbol), 1)
    equity = _pooled_equity(pnls, pool_base)
    n_returns = max(len(equity) - 1, 0)
    periods_per_year = (n_returns / years) if years > 0 and n_returns else 1.0

    exp = ExperimentInput(
        experiment_id=declaration.experiment_id,
        params_fingerprint=fingerprint,
        params_version=params.meta.version,
        years=years,
        periods_per_year=periods_per_year,
        equity=equity,
        trades=trades,
        latencies_ms=(),
        notes=_NOTES,
    )
    metrics_row = experiment_metrics(exp)
    returns = _equity_returns(equity)
    if len(returns) >= 2:
        own_sr = sharpe_ratio(returns)
        trial_sharpes = _trial_trade_sharpes(years, own_sr)
        dsr = deflated_sharpe_ratio(returns, trial_sharpes, H2_N_TRIALS)
    else:
        own_sr = math.nan
        trial_sharpes = _trial_trade_sharpes(years, math.nan)
        dsr = math.nan
    gate = is_gate(pf=metrics_row.profit_factor, dsr=dsr, trades=len(pnls))

    _ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    report_path = _ARTIFACT_DIR / f"{declaration.experiment_id}-report.md"
    report_path.write_text(build_experiment_report(exp), encoding="utf-8")
    recorded_path = report_path.relative_to(_ROOT).as_posix()

    payload: dict[str, Any] = {
        "window": {
            "start": str(IS_WINDOW_START),
            "end_exclusive": str(IS_WINDOW_END),
            "years": years,
        },
        "symbols": per_symbol,
        "scenario_adv_shares": adv_scenario,
        "pooled": {
            "trades": len(pnls),
            "sharpe": metrics_row.sharpe,
            "sortino": metrics_row.sortino,
            "profit_factor": metrics_row.profit_factor,
            "max_drawdown": metrics_row.max_drawdown,
            "cagr": metrics_row.cagr,
            "hit_rate": metrics_row.hit_rate,
            "expectancy": metrics_row.expectancy,
        },
        "policy": {
            "sentiment": "neutral (declared tape substitution, report §8)",
            "adx": None,
            "resistance_levels": (),
            "regime_adjustment": 0.0,
            "mtf_aligned": False,
            "shariah_review": "research-scope assumption (source_url documented)",
        },
        "h2": {
            "entry_policy": (
                "washout-first-of-day: first in-window bar per ET session "
                "(RSI(14)<40 & volume>1.5x same-slot prior-20-session mean), "
                "signal bars 09:45-14:30 ET, hold to close"
            ),
            "selected_signals": selected_signals,
            "exit_stack": {
                "eod_flatten": "15:45 ET (live no-overnight mandate)",
                "smart_exit": False,
                "stop_floor_min_stop_pct_of_price": H2_STOP_FLOOR,
            },
            "experiment_params": (
                "risk.sizing.min_stop_pct_of_price 0.004->0.015 + H2 meta "
                "attribution via the frozen EXP-005-params.json; repo "
                "params.yaml untouched"
            ),
        },
        "selection": {
            "dsr": _finite_or_none(dsr),
            "own_sr_trade_units": _finite_or_none(own_sr),
            "trial_sharpes_trade_units": list(trial_sharpes),
            "n_trials": H2_N_TRIALS,
            "recorded_trials": [
                {
                    "experiment_id": experiment_id,
                    "annualized_sharpe": sharpe,
                    "trades": trial_trades,
                }
                for experiment_id, sharpe, trial_trades in _RECORDED_TRIALS
            ],
            "recipe": (
                "per-trade units; candidate series = pooled equity per-step "
                "returns; SR0 dispersion = recorded trials + the candidate's "
                "own Sharpe; N = mechanical attempts (N0=4 + EXP-004 + this "
                "run)"
            ),
        },
        "gate": {
            "stage": gate.stage,
            "passed": gate.passed,
            "checks": [
                {
                    "rule": check.rule,
                    "passed": check.passed,
                    "detail": check.detail,
                }
                for check in gate.checks
            ],
        },
        "expected_death_note": (
            "H2's mechanism and count-pass evidence were declared before the "
            "run (EXP-005-signal-counts.json); the frozen IS gate decides "
            "adopted/rejected — the run measures, it does not tune."
        ),
        "declaration_fingerprint": fingerprint,
    }

    return ExperimentResult(
        verdict="adopted" if gate.passed else "rejected",
        result_payload=payload,
        result_kind="is_result",
        report_path=recorded_path,
    )


H2_HYPOTHESIS = (
    "فرضية H2 (دورة الإصلاح P1-5-R3، اليوم 2، الفرع A): أول إشارة ذعر "
    "حجمي في الجلسة — RSI(14)<40 وحجم أعلى من 1.5x متوسط نفس شريحة الوقت "
    "خلال آخر 20 جلسة سابقة — داخل نافذة 09:45-14:30 ET، مع الإغلاق اليومي "
    "الإلزامي 15:45 وتثبيت حد التوقف عند 1.5% وتعطيل الخروج الذكي، تعبُر "
    "بوابة IS المجمَّدة (PF >= 1.3 و DSR >= 0.95 و >= 181 صفقة) على نافذة "
    "2022-01..2025-06 بنموذج التعبئة نفسه (دخول عند سقف 15bps وخروج EOD "
    "عند 15bps)، والتنفيذ يبدأ من الشمعة التالية لشمعة الإشارة بلا تعبئة "
    "على شمعة الإشارة نفسها. "
    "Prediction (explicit assumptions, declared before the run; all P&L "
    "numbers are NET of the engine's worst-case fill booking — entry "
    "exactly at the signal-bar close worsened by the full 15bps cap, EOD "
    "exit exactly 15bps adverse — and of sell-side fees; the $0.34 ~ "
    "12bps R1-measured round-trip cost line is quoted as context, not "
    "double-counted): win rate 55%; average winner +75bps, average loser "
    "-45bps -> central net expectation +21bps per trade (0.55 x 75 - "
    "0.45 x 45) -> PF RANGE ~ 1.2-2.5, central ~2.0 (0.55 x 75 / "
    "(0.45 x 45) ~ 2.04; edge case 50% win x ratio 1.2 -> 1.20); "
    "declared P(PF >= 1.3) ~ 70%. Required condition (redefined "
    "explicitly as a positive net expectation after cost): the central "
    "+21bps net is strictly > 0; the earlier 'minimum gross move of "
    "38bps' phrasing mixed gross and net conventions and is withdrawn. "
    "n = 3528 counted selections over the 41.95-month IS window "
    "(count-signals artifact EXP-005-signal-counts.json; not assumed; "
    "expected engine trades ~= n, EXP-004 fidelity 5601/5604). "
    "Contrast: H1 measured 33.5% win rate and ~1.0 win/loss ratio (PF "
    "0.51, rejected) — H2's declared assumptions (55% win, ratio 1.67) "
    "test a different outcome distribution produced by the washout entry "
    "event."
)

H2_CHANGED_PARAM = "strategy.entry_policy (dip-first-of-day -> washout-first-of-day)"

H2_OLD_VALUE = (
    "dip-first-of-day entries + EOD-flatten exit stack (H1/EXP-004 — stop "
    "floor 1.5%, smart-exit off; recorded EXP-004: PF 0.5052, 5601 trades, "
    "IS gate rejected)"
)

H2_NEW_VALUE = (
    "washout-first-of-day: first in-window bar per ET session with "
    "RSI(14)<40 and volume > 1.5x its same-slot prior-20-session mean "
    "(09:45-14:30 ET; no MACD/EMA/onset condition), same EOD-flatten 15:45 "
    "exit stack, smart-exit off, stop floor 1.5% "
    "(risk.sizing.min_stop_pct_of_price 0.004->0.015, experiment-only "
    "params file EXP-005-params.json — repo params.yaml untouched). "
    "Expectation = mean of the prior up-to-20 same-slot observations "
    "(fewer priors use what exists; the very first observation of a slot "
    "never signals). Execution: order effective from the bar AFTER the "
    "signal bar (no same-bar fill), marketable limit at the signal-bar "
    "close worsened by execution.max_entry_slippage_bps. Sources (charter "
    "§12.3): 14, 1.5 and 20 are the legacy rule constants "
    "(indicators.py:467, shared/risk_constants.py:210, "
    "technical_analysis/main.py:374 — the 20-session mean applied per ET "
    "clock slot); 40 is the declared a-priori cut inside the legacy "
    "bearish RSI<45 band."
)

H2_REASON = (
    "P1-5-R3 repair cycle day 2, branch A after H1/EXP-004 died at the IS "
    "gate. Mechanism: when a stock prints its first 09:45-14:30 ET bar "
    "with RSI(14)<40 and volume above 1.5x its time-of-day expectation "
    "(same ET 5m clock slot, prior up-to-20 sessions; fewer priors use "
    "what exists — the first observation of a slot never signals), forced "
    "sellers are climaxing while the tape is already deeply oversold, so "
    "the remaining session is expected to rebound. Required condition "
    "(redefined explicitly as a positive net expectation after cost — "
    "see the hypothesis field for the full prediction, assumptions and "
    "conventions; the earlier 38bps gross-move phrasing is withdrawn). "
    "H2 is NOT H1 plus a filter (charter §7 exclusion item 7): H1 "
    "required a trend-confirmed fresh dip onset (MACD hist<0 & "
    "EMA9<EMA21); H2 requires a session volume climax with deep oversold "
    "RSI and NO trend confirmation at all — a DIFFERENT ENTRY EVENT "
    "(حدث دخول مختلف), not an independent action: the day-level "
    "intersection with H1 is high (3168 of 3528 H2 days, ~90%) while the "
    "exact entry-bar intersection is only 265 of 3528 (7.5%; H1 counted "
    "5604 selections)."
)


_DECLARATIONS: dict[str, dict[str, str]] = {
    H2_EXPERIMENT_ID: {
        "hypothesis": H2_HYPOTHESIS,
        "changed_param": H2_CHANGED_PARAM,
        "old_value": H2_OLD_VALUE,
        "new_value": H2_NEW_VALUE,
        "reason": H2_REASON,
    }
}


def _code_provenance() -> str:
    """Owner-ordered code provenance, resolved per path (never positional).

    Each artifact behind the H2 numbers is pinned to the last commit that
    touched it, resolved explicitly with ``git log -1 -- <path>``: the
    entry rule (``backtester/policies.py``), the runner itself, and the
    fill model (``backtester/engine.py`` + ``backtester/fills.py``).
    Positional revs (HEAD~1, ...) are deliberately NOT used — they shift
    the moment a new commit lands. The printed sentence also declares the
    pinning mechanism: the entry rule lives in code constants pinned by
    its own commit — not by the params fingerprint, whose coverage is the
    params model only. Fail-closed: a declaration without its code
    provenance is not the declared experiment.
    """
    groups: tuple[tuple[str, tuple[str, ...]], ...] = (
        ("entry rule", ("backtester/policies.py",)),
        ("runner", ("backtester/run_h2_experiment.py",)),
        ("fill model", ("backtester/engine.py", "backtester/fills.py")),
    )
    resolved: list[str] = []
    for label, paths in groups:
        try:
            completed = subprocess.run(
                ["git", "log", "-1", "--format=%H", "--", *paths],
                check=True,
                capture_output=True,
                text=True,
                cwd=str(_ROOT),
            )
        except (OSError, subprocess.CalledProcessError) as exc:
            raise ValueError(
                f"git provenance unavailable — fail-closed: {exc}"
            ) from exc
        commit = completed.stdout.strip()
        if not commit:
            raise ValueError(f"no git history for {label} — fail-closed")
        resolved.append(f"{label} {commit[:12]}")
    return (
        " Code provenance (per-path last commits): "
        + "; ".join(resolved)
        + ". Entry rule pinned by its code commit above, not by the params "
        "fingerprint (params model only)."
    )


def _canonical_declaration(
    experiment_id: str = H2_EXPERIMENT_ID,
) -> ExperimentDeclaration:
    """The runner-owned declaration — fingerprint from the frozen file."""
    fields = _DECLARATIONS.get(experiment_id)
    if fields is None:
        raise ValueError(f"no canonical declaration for {experiment_id!r}")
    params, _raw = _load_frozen()
    return ExperimentDeclaration(
        experiment_id=experiment_id,
        hypothesis=fields["hypothesis"],
        changed_param=fields["changed_param"],
        old_value=fields["old_value"] or None,
        new_value=fields["new_value"],
        reason=fields["reason"] + _code_provenance(),
        params_fingerprint=params_fingerprint(params),
        experiment_date=date.today(),
    )


def _result_file(experiment_id: str) -> Path:
    return _ARTIFACT_DIR / f"{experiment_id}-result.json"


def _declare(*, dry_run: bool = False) -> int:
    """Order 7: declare EXP-005 — reads the H2 settings, never runs H1.

    The declaration row is built HERE from the frozen H2 params file; the
    experiments CLI only inserts the row (it never executes a backtest).
    The runner wired for any later ``run`` is ``run_h2``, and the
    fingerprint is computed from the frozen file — the CLI has no option
    that could accept a hand-typed value.
    """
    from backtester.experiments import main as experiments_main

    declaration = _canonical_declaration()
    fp = declaration.params_fingerprint
    argv = [
        "declare",
        "--experiment-id",
        declaration.experiment_id,
        "--hypothesis",
        declaration.hypothesis,
        "--changed-param",
        declaration.changed_param,
    ]
    if declaration.old_value is not None:
        argv += ["--old-value", declaration.old_value]
    argv += [
        "--new-value",
        declaration.new_value,
        "--reason",
        declaration.reason,
        "--params-fingerprint",
        fp,
        "--date",
        declaration.experiment_date.isoformat(),
    ]

    print(f"experiment_id      : {declaration.experiment_id}")
    print(f"params_fingerprint : {fp}  (computed from the frozen H2 file)")
    print(f"experiment_date    : {declaration.experiment_date.isoformat()}")
    print(f"changed_param      : {declaration.changed_param}")
    print(f"old_value          : {declaration.old_value}")
    print(f"new_value          : {declaration.new_value}")
    print(f"hypothesis         : {declaration.hypothesis}")
    print(f"reason             : {declaration.reason}")
    print(f"declare argv       : {argv}")
    print(
        "runner wired       : run_h2 — declare only inserts the declaration "
        "row; it never executes any backtest (H1 is not re-run)"
    )
    if dry_run:
        print("dry-run: nothing written to the registry (no DB connection)")
        return 0
    return experiments_main(argv, runner=run_h2)


def _compute_output(experiment_id: str = H2_EXPERIMENT_ID) -> int:
    result = run_h2(_canonical_declaration(experiment_id))
    payload = {
        "verdict": result.verdict,
        "result_kind": result.result_kind,
        "report_path": result.report_path,
        "result_payload": result.result_payload,
    }
    out_path = _result_file(experiment_id)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"compute-output written: {out_path} verdict={result.verdict}")
    return 0


def _record(experiment_id: str = H2_EXPERIMENT_ID) -> int:
    result_path = _result_file(experiment_id)
    if not result_path.is_file():
        print("4: no compute output — run compute-output first", file=sys.stderr)
        return 4
    raw: Any = json.loads(result_path.read_text(encoding="utf-8"))

    def _recording_runner(_declaration: ExperimentDeclaration) -> ExperimentResult:
        return ExperimentResult(
            verdict=str(raw["verdict"]),
            result_payload=dict(raw["result_payload"]),
            result_kind=str(raw["result_kind"]),
            report_path=raw.get("report_path"),
        )

    from core.data.db import connect as db_connect

    from backtester.experiments import _emit, _resolve_dsn, run_guarded

    conn: Any = db_connect(_resolve_dsn(None))
    try:
        result = run_guarded(conn, experiment_id, _recording_runner)
        _emit(
            "result_recorded",
            experiment_id=experiment_id,
            verdict=result.verdict,
            result_kind=result.result_kind,
        )
        return 0
    finally:
        conn.close()


def _optional_id(args: Sequence[str], default: str = H2_EXPERIMENT_ID) -> str:
    positionals = [token for token in args[1:] if not token.startswith("--")]
    return positionals[0] if positionals else default


def main(argv: Sequence[str] | None = None) -> int:
    args = list(argv if argv is not None else sys.argv[1:])

    for token in args:
        if token == "--params-fingerprint" or token.startswith("--params-fingerprint="):
            print(
                "4: hand-typed fingerprints are refused — the runner computes "
                "the params_fingerprint from the frozen EXP-005 params file",
                file=sys.stderr,
            )
            return 4

    if args and args[0] == "fingerprint":
        return _fingerprint()
    if args and args[0] == "count-signals":
        return _count_signals()
    if args and args[0] == "declare":
        return _declare(dry_run="--dry-run" in args)
    if args and args[0] == "compute-output":
        return _compute_output(_optional_id(args))
    if args and args[0] == "record":
        return _record(_optional_id(args))

    from backtester.experiments import main as experiments_main

    return experiments_main(args, runner=run_h2)


if __name__ == "__main__":
    raise SystemExit(main())
