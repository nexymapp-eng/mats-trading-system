"""EXP-004 — the H1 hypothesis run of the P1-5-R3 repair cycle.

The first cycle attempt (D0 = 2026-10-17, Branch A→B per the frozen
charter): re-measure a STRUCTURAL entry redesign on the same IS window
(2022-01..2025-06, 8 §7.5 symbols) through the live engine (golden rule
C2), then verdict with the frozen IS gate.

H1 (owner-approved verbatim «نفّذ H1 كما هو معرَّف (موصى به)»): entry =
first FRESH ``dn_all`` onset of the session (RSI(14) < 45 AND MACD
histogram < 0 AND EMA9 < EMA21), signal bars 09:45-14:30 ET only; hold
to the close; mandatory EOD flatten 15:45 ET (the live no-overnight
mandate); smart-exit DISABLED; stop floor 1.5% via experiment-only
params (``risk.sizing.min_stop_pct_of_price`` 0.004 → 0.015,
``model_copy`` chain — the repo ``params.yaml`` is untouched, and the
declaration carries the MODIFIED fingerprint). The three charter design
constraints it answers: cost awareness, reduced churn (≤ one entry per
symbol-day), and an explainable structural reason per entry. The H1
diagnostics documented the honest expectation — death: barrier/hold-to-
EOD structures capped at pooled pf ≈ 0.42-0.53, all trade Sharpes < 0,
and the DSR-required per-trade SR ≈ 0.55 unreachable. This run exists to
MEASURE the declared hypothesis, not to be improved after seeing it.

Pre-declared mechanical decision rule (charter §6, thresholds read from
:mod:`backtester.cycle_gates` ONLY — never re-literaled here)::

    gate = is_gate(pf=pooled IS profit_factor, dsr=DSR, trades=pooled n)
    verdict = "adopted" iff gate.passed, else "rejected"
    gate.passed iff PF >= 1.3 AND DSR (probability) >= 0.95
                AND trades >= 181 (>= 4.3/month over 42 months)

DSR (Bailey & López de Prado 2014, frozen unit :mod:`backtester.dsr`;
charter §6 definition quoted): all Sharpes in PER-TRADE units. The
candidate series is the per-step simple return series of the pooled
equity curve (:func:`backtester.report._equity_returns` — the SAME
series whose per-trade scaling the report stack annualizes, so the
conversion below is exact). ``Var(SR_trials)`` is estimated from the
recorded completed trials (EXP-001..003, annualized Sharpes and trade
counts verbatim from their recorded result payloads) converted with
:func:`backtester.dsr.trade_unit_sharpe` at the same window years, plus
the candidate's own per-trade Sharpe (the full selection pool — the
dispersion is measured over every Sharpe available at selection time);
``n_trials`` = 5 is the mechanical attempt count (N0 = 4 at the freeze
+ this run). Degenerate candidates (fewer than two trades) take NaN —
fail-closed, and NaN fails the gate.

Pooling (declared): identical composition to EXP-001 — every symbol's
closed trades pooled chronologically by exit bar onto ONE equity curve
whose base is the COMBINED book (``reference_equity`` x n_symbols);
profit_factor reads the pooled PnL book. Years are the exact window
span; ``periods_per_year`` is the empirical trade frequency (the
trade-based Sharpe convention the trial conversion relies on).

Execution fidelity (declared): ``eod_flatten=True`` replays the live
mandate (EXP-001..003 ran without it — the discovered P1-5-R3 fidelity
gap); ``smart_exit=False`` (H1's declared exit stack is stop + EOD
flat); stop floor 0.015 as above. ADV scenario, review scope, and
C6 determinism are the EXP-001 declarations, reused verbatim.
"""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from core.compliance.gate import REVIEW_APPROVED, GateReviewRecord
from core.config.params import load_params, params_fingerprint

from backtester.cycle_gates import is_gate
from backtester.data.cache import BarsCache
from backtester.data.score_strip import build_score_strip
from backtester.dsr import deflated_sharpe_ratio, sharpe_ratio, trade_unit_sharpe
from backtester.engine import run_backtest
from backtester.experiments import ExperimentDeclaration, ExperimentResult
from backtester.policies import dip_first_of_day_scores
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

    from core.config.params import Params

__all__ = ["H1_EXPERIMENT_ID", "H1_STOP_FLOOR", "run_h1"]

# ─────────────────────────────────────────────────────────────────────────
# Declared experiment constants (quoted from the governing documents —
# nothing here is tuned; thresholds stay in cycle_gates.py).
# ─────────────────────────────────────────────────────────────────────────

H1_EXPERIMENT_ID = "EXP-004"
#: The H1 declared stop floor (fraction of entry price; experiment params).
H1_STOP_FLOOR = 0.015
#: Mechanical attempt count at selection time: N0 = 4 frozen at D0 + this
#: run (charter: attempts are counted mechanically, no hiding).
H1_N_TRIALS = 5

#: Recorded completed trials (charter §6: Var(SR_trials) from the recorded
#: Sharpes, converted to per-trade units). Values are verbatim from the
#: recorded result payloads of EXP-001..003 (docs/agent-artifacts/P1-5/).
_RECORDED_TRIALS: tuple[tuple[str, float, int], ...] = (
    ("EXP-001", -13.320461530563001, 4170),
    ("EXP-002", -28.703380102044424, 2282),
    ("EXP-003", -6.789628609117399, 4410),
)

_REVIEW_SOURCE_URL = (
    "backtest://EXP-004/research-scope-assumption — offline replay only; "
    "human shariah licensing (E-C) remains mandatory before any paper "
    "trading (plan R8/§7.5)"
)

_NOTES = (
    "EXP-004 H1 run (P1-5-R3 repair cycle, Branch A→B; IS 2022-01..2025-06, "
    "8 §7.5 symbols). H1: dip-first-of-day entries (first fresh dn_all "
    "onset per session, 09:45-14:30 ET) + mandatory EOD flatten 15:45 + "
    "stop floor 1.5% (experiment params) + smart-exit disabled. Verdict "
    "rule: the frozen IS gate read from cycle_gates (PF >= 1.3 AND DSR "
    ">= 0.95 AND trades >= 181). DSR in per-trade units: candidate series "
    "= pooled equity per-step returns; Var(SR_trials) from recorded "
    "EXP-001..003 Sharpes + the candidate's own; n_trials = 5 mechanical. "
    "Pooling: EXP-001 composition verbatim (one curve, combined-book base, "
    "empirical trade frequency). Documented death expectation from the H1 "
    "diagnostics: pooled pf ~0.46-0.53, all trade Sharpes < 0."
)


def _h1_params(params: Params) -> Params:
    """The experiment-params chain: the declared 1.5% stop floor ONLY."""
    sizing = params.risk.sizing.model_copy(
        update={"min_stop_pct_of_price": H1_STOP_FLOOR}
    )
    risk = params.risk.model_copy(update={"sizing": sizing})
    return params.model_copy(update={"risk": risk})


def _research_scope_review() -> GateReviewRecord:
    """The documented research-scope Shariah record (R8 — see module doc)."""
    return GateReviewRecord(
        status=REVIEW_APPROVED,
        next_review_due=cast("date", IS_WINDOW_END.date()),
        source_url=_REVIEW_SOURCE_URL,
    )


def _finite_or_none(value: float) -> float | None:
    """JSON-safe rendering: non-finite statistic values become null."""
    return float(value) if math.isfinite(value) else None


def _trial_trade_sharpes(years: float, own_sr: float) -> tuple[float, ...]:
    """Recorded trials in per-trade units + the candidate's own Sharpe."""
    recorded = tuple(
        trade_unit_sharpe(sharpe, years, trades)
        for _, sharpe, trades in _RECORDED_TRIALS
    )
    return (*recorded, own_sr)


def run_h1(declaration: ExperimentDeclaration) -> ExperimentResult:
    """Build, replay, pool, gate — and return the H1 experiment result.

    Raises:
        ValueError: fail-closed when the experiment-params fingerprint
            differs from the declared one (the run would not be the
            declared experiment) or when the store cannot serve the
            window.
    """
    params: Params = load_params()
    h1_params = _h1_params(params)
    fingerprint = params_fingerprint(h1_params)
    if fingerprint != declaration.params_fingerprint:
        raise ValueError(
            "live params fingerprint differs from the declared one — "
            "the run would not be the declared experiment (fail-closed)"
        )

    cache = BarsCache()
    review = _research_scope_review()
    adv_scenario = float(params.costs.slippage.adv_min_shares)
    window_days = (IS_WINDOW_END - IS_WINDOW_START).days
    years = window_days / 365.25

    per_symbol: dict[str, dict[str, object]] = {}
    timed_trades: list[tuple[datetime, TradeSummary]] = []
    for symbol in is_symbols(cache):
        strip = build_score_strip(
            symbol,
            h1_params,
            window_start=IS_WINDOW_START,
            window_end=IS_WINDOW_END,
            cache=cache,
        )
        # H1 replaces the composed entry scores with the declared dip
        # policy — the strip keeps everything else (bars, ADV, flags).
        policy_scores = dip_first_of_day_scores(strip.bars.close_ts, strip.bars.closes)
        bars = replace(strip.bars, scores=policy_scores)
        result = run_backtest(
            bars,
            h1_params,
            review,
            adv_shares=adv_scenario,
            eod_flatten=True,
            smart_exit=False,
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
            "bars": result.bars,
            "trades": len(result.trades),
            "open_positions": len(result.open_positions),
            "final_equity": result.final_equity,
            "iex_adv_mean_shares": strip.adv_shares,
        }

    timed_trades.sort(key=lambda item: item[0])
    pnls = [summary.pnl for _, summary in timed_trades]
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
        trades=tuple(summary for _, summary in timed_trades),
        latencies_ms=(),
        notes=_NOTES,
    )
    metrics_row = experiment_metrics(exp)

    # DSR in per-trade units (charter §6 recipe): the candidate series is
    # the same per-step equity-return series the report stack annualizes,
    # so trade_unit_sharpe() on the recorded annualized Sharpes is exact.
    returns = _equity_returns(equity)
    if len(returns) >= 2:
        own_sr = sharpe_ratio(returns)
        trial_sharpes = _trial_trade_sharpes(years, own_sr)
        dsr = deflated_sharpe_ratio(returns, trial_sharpes, H1_N_TRIALS)
    else:  # fewer than two trades — degenerate, fail-closed
        own_sr = math.nan
        trial_sharpes = _trial_trade_sharpes(years, own_sr)
        dsr = math.nan
    gate = is_gate(pf=metrics_row.profit_factor, dsr=dsr, trades=len(pnls))

    artifact_dir = (
        Path(__file__).resolve().parents[1] / "docs" / "agent-artifacts" / "P1-5-R3"
    )
    artifact_dir.mkdir(parents=True, exist_ok=True)
    report_path = artifact_dir / f"{declaration.experiment_id}-report.md"
    report_path.write_text(build_experiment_report(exp), encoding="utf-8")
    recorded_path = report_path.relative_to(
        Path(__file__).resolve().parents[1]
    ).as_posix()

    payload: dict[str, object] = {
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
        "h1": {
            "entry_policy": (
                "dip-first-of-day: first fresh dn_all onset per session "
                "(RSI(14)<45 & macd_hist<0 & EMA9<EMA21), signal bars "
                "09:45-14:30 ET, hold to close"
            ),
            "exit_stack": {
                "eod_flatten": "15:45 ET (live no-overnight mandate)",
                "smart_exit": False,
                "stop_floor_min_stop_pct_of_price": H1_STOP_FLOOR,
            },
            "experiment_params": (
                "risk.sizing.min_stop_pct_of_price 0.004->0.015 via "
                "model_copy chain; repo params.yaml untouched"
            ),
        },
        "selection": {
            "dsr": _finite_or_none(dsr),
            "own_sr_trade_units": _finite_or_none(own_sr),
            "trial_sharpes_trade_units": [
                _finite_or_none(value) for value in trial_sharpes
            ],
            "n_trials": H1_N_TRIALS,
            "recorded_trials": [
                {
                    "experiment_id": experiment_id,
                    "annualized_sharpe": sharpe,
                    "trades": trades,
                }
                for experiment_id, sharpe, trades in _RECORDED_TRIALS
            ],
            "recipe": (
                "per-trade units; candidate series = pooled equity per-step "
                "returns; SR0 dispersion = recorded trials + the candidate's "
                "own Sharpe; N = mechanical attempts (N0=4 + this run)"
            ),
        },
        "gate": {
            "stage": gate.stage,
            "passed": gate.passed,
            "checks": [
                {"rule": check.rule, "passed": check.passed, "detail": check.detail}
                for check in gate.checks
            ],
        },
        "expected_death_note": (
            "H1 diagnostics documented pooled pf ~0.46-0.53 and all trade "
            "Sharpes < 0 before this run; the run measures, it does not tune."
        ),
        "declaration_fingerprint": declaration.params_fingerprint,
    }
    return ExperimentResult(
        verdict="adopted" if gate.passed else "rejected",
        result_payload=payload,
        result_kind="is_result",
        report_path=recorded_path,
    )


# ─────────────────────────────────────────────────────────────────────────
# The EXP-004 orchestration — one canonical declaration, three phases
# (the EXP-001 boundary pattern verbatim: declare BEFORE compute, the
# heavy compute on the tested host, the registry boundary in compose).
# ─────────────────────────────────────────────────────────────────────────

#: H1 is the declared first hypothesis of the frozen P1-5-R3 charter,
#: owner-approved on D0 («نفّذ H1 كما هو معرَّف (موصى به)») — the
#: hypothesis below is falsifiable by the frozen IS gate itself.
H1_HYPOTHESIS = (
    "فرضية H1 (دورة P1-5-R3): سياسة «أول تراجع يومي» — أول بزوغ جديد لحالة "
    "dn_all (RSI<45 و macd_hist<0 و EMA9<EMA21) داخل نافذة 09:45-14:30 ET — "
    "مع الإغلاق اليومي الإلزامي 15:45 وحد توقف 1.5% وتعطيل الخروج الذكي، "
    "تعبر بوابة IS المجمَّدة (PF ≥ 1.3 و DSR ≥ 0.95 و ≥ 181 صفقة) على نافذة "
    "2022-01..2025-06"
)
H1_CHANGED_PARAM = (
    "strategy.entry_policy + exit_stack (stop floor / EOD flatten / smart-exit)"
)
H1_OLD_VALUE = (
    "composed-score entries + smart-exit exits (v0.9.0 — EXP-001..003 replay)"
)
H1_NEW_VALUE = (
    "dip-first-of-day entries (first fresh dn_all onset per session, "
    "09:45-14:30 ET, hold to close) + mandatory EOD flatten 15:45 + "
    "risk.sizing.min_stop_pct_of_price 0.004→0.015 (experiment params only) + "
    "smart-exit disabled"
)
H1_REASON = (
    "session P1-5-R3 H1 (owner-approved «نفّذ H1 كما هو معرَّف (موصى به)»): "
    "the pre-declaration diagnostics showed every tested prior structure "
    "capped at pooled pf ~0.54 (ruler friction ~30bps round trip > the "
    "conditional edge). H1 addresses the three charter design constraints — "
    "cost awareness, reduced churn (≤ one entry per symbol-day), and an "
    "explainable structural entry — and replays the live no-overnight "
    "mandate verbatim (the discovered fidelity gap). Documented death "
    "expectation: pooled pf ~0.46-0.53."
)

#: One canonical declaration shape (R5 — single source); unknown ids are
#: refused (fail-closed).
_DECLARATIONS: dict[str, dict[str, str]] = {
    H1_EXPERIMENT_ID: {
        "hypothesis": H1_HYPOTHESIS,
        "changed_param": H1_CHANGED_PARAM,
        "old_value": H1_OLD_VALUE,
        "new_value": H1_NEW_VALUE,
        "reason": H1_REASON,
    },
}


def _canonical_declaration(
    experiment_id: str = H1_EXPERIMENT_ID,
) -> ExperimentDeclaration:
    """The single declaration shape every phase uses (R5 — one source).

    The fingerprint is the H1 EXPERIMENT-params fingerprint (the declared
    1.5% stop floor included) — never the base params'.
    """
    fields = _DECLARATIONS.get(experiment_id)
    if fields is None:
        raise ValueError(
            f"no canonical declaration for {experiment_id!r} — fail-closed"
        )
    params = load_params()
    return ExperimentDeclaration(
        experiment_id=experiment_id,
        hypothesis=fields["hypothesis"],
        changed_param=fields["changed_param"],
        old_value=fields["old_value"] or None,
        new_value=fields["new_value"],
        reason=fields["reason"],
        params_fingerprint=params_fingerprint(_h1_params(params)),
        experiment_date=date.today(),
    )


def _result_file(experiment_id: str) -> Path:
    return (
        Path(__file__).resolve().parents[1]
        / "docs"
        / "agent-artifacts"
        / "P1-5-R3"
        / f"{experiment_id}-result.json"
    )


def _declare(experiment_id: str = H1_EXPERIMENT_ID) -> int:
    """Phase 1 — append the immutable declaration row (registry boundary)."""
    from backtester.experiments import main as experiments_main

    declaration = _canonical_declaration(experiment_id)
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
        declaration.params_fingerprint,
        "--date",
        declaration.experiment_date.isoformat(),
    ]
    return experiments_main(argv, runner=run_h1)


def _compute_output(experiment_id: str = H1_EXPERIMENT_ID) -> int:
    """Phase 2 — the heavy compute on the tested host (no DB access)."""
    import json

    result = run_h1(_canonical_declaration(experiment_id))
    result_file = _result_file(experiment_id)
    result_file.parent.mkdir(parents=True, exist_ok=True)
    result_file.write_text(
        json.dumps(
            {
                "verdict": result.verdict,
                "result_kind": result.result_kind,
                "report_path": result.report_path,
                "result_payload": result.result_payload,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return 0


def _record(experiment_id: str = H1_EXPERIMENT_ID) -> int:
    """Phase 3 — the registry boundary: re-verify, then append the result."""
    import json
    import sys

    from core.data.db import connect as db_connect

    from backtester.experiments import (
        _emit,
        _resolve_dsn,
        run_guarded,
    )

    result_file = _result_file(experiment_id)
    if not result_file.is_file():
        sys.stderr.write("4: no compute output — run compute-output first\n")
        return 4
    raw = json.loads(result_file.read_text(encoding="utf-8"))

    def _recording_runner(_declaration: ExperimentDeclaration) -> ExperimentResult:
        return ExperimentResult(
            verdict=str(raw["verdict"]),
            result_kind=str(raw["result_kind"]),
            report_path=str(raw["report_path"]),
            result_payload=raw["result_payload"],
        )

    # The opener seam is Any on purpose — the real psycopg Connection
    # satisfies the narrow _Db surface run_guarded uses (the experiments
    # CLI's own pattern, experiments.main).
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


def main(argv: Sequence[str] | None = None) -> int:
    """CLI boundary: ``declare`` / ``compute-output`` / ``record`` phases,
    each with an optional experiment id (default EXP-004)."""
    import sys

    if argv is None:
        argv = sys.argv[1:]
    if argv and argv[0] in ("declare", "compute-output", "record"):
        experiment_id = (
            argv[1]
            if len(argv) > 1 and not argv[1].startswith("-")
            else H1_EXPERIMENT_ID
        )
        if argv[0] == "declare":
            return _declare(experiment_id)
        if argv[0] == "compute-output":
            return _compute_output(experiment_id)
        return _record(experiment_id)
    from backtester.experiments import main as experiments_main

    return experiments_main(argv, runner=run_h1)


if __name__ == "__main__":
    raise SystemExit(main())
