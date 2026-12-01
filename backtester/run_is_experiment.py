"""EXP-001 — the first full In-Sample backtest (session P1-5 step 3).

The runner behind the FIX-C8 gate: builds the historical score strip per
symbol (:mod:`backtester.data.score_strip`), replays it through the live
engine (:func:`backtester.engine.run_backtest` — golden rule C2), and
hands the pooled result to the report stack (:mod:`backtester.report`,
whose metrics come from :mod:`backtester.metrics` — §4.5 test fairness:
this module computes NO metric itself). The returned
:class:`~backtester.experiments.ExperimentResult` is appended to
``experiments_log`` by the experiments CLI.

Pre-declared mechanical decision rule (the hypothesis verbatim from the
session spec: «الاستراتيجية كما هي تُظهر PF ≥ 1.3 داخل العينة»)::

    verdict = "adopted"  iff pooled IS profit_factor is defined and >= 1.3
    verdict = "rejected" otherwise (including zero trades / undefined PF;
             an infinite PF — no losing trade — satisfies the hypothesis)

Pooling (declared): the engine replays one symbol per call (engine.py —
multi-symbol replay is a later composition over per-symbol results).
EXP-001's declared composition pools every symbol's closed trades
chronologically by exit bar onto ONE equity curve whose base is the
COMBINED book — ``reference_equity`` x the number of replayed symbols —
because each per-symbol replay starts from its own ``reference_equity``;
profit_factor reads the pooled PnL book (base-invariant). Years are the
exact window span; ``periods_per_year`` is the empirical trade frequency
(trade-based Sharpe convention), declared in the report notes.

Replay policy (declared, P1-5 report §8 — owner-approved E-B-1 scope):
sentiment enters at its NEUTRAL state; adx/resistance enter absent;
regime adjustment stays at the composer default 0.0; ``mtf_aligned=False``
(the conservative constant — every entry passes the §17 confirmation
gate). ADV is the declared scenario input
``params.costs.slippage.adv_min_shares`` (the §7.5 floor): the IEX-only
store cannot observe consolidated volume (P1-1 §3 — IEX ≈ 2-3% of tape),
the §7.5 universe was selected on consolidated ADV > 10M, and
understating ADV overstates the size-impact term — the conservative
side (H5). The IEX-derived window means ride in the payload as
diagnostics.

The Shariah review record is a RESEARCH-SCOPE assumption (status
approved, source_url documented): a backtest trades nothing, and the
human E-C licensing gate for any real paper trading remains untouched
and mandatory (R8 scope: trading, not offline research replays).

C6: the run is a pure function of the cached bars + params + this
module's declared constants — identical inputs replay bit-identically.
"""

from __future__ import annotations

import math
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import pandas as pd
from core.compliance.gate import REVIEW_APPROVED, GateReviewRecord
from core.config.params import load_params, params_fingerprint

from backtester.data.cache import BarsCache
from backtester.data.score_strip import build_score_strip
from backtester.engine import run_backtest
from backtester.experiments import ExperimentDeclaration, ExperimentResult
from backtester.report import (
    ExperimentInput,
    TradeSummary,
    build_experiment_report,
    experiment_metrics,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from core.config.params import Params

__all__ = ["IS_WINDOW_END", "IS_WINDOW_START", "PF_ADOPT_THRESHOLD", "run_exp001"]

# ─────────────────────────────────────────────────────────────────────────
# Declared experiment constants (quoted from the governing documents —
# the same class as engine.py's ATR14; nothing here is tuned).
# ─────────────────────────────────────────────────────────────────────────

#: In-Sample window start — session spec: IS = 2022-01 → 2025-06.
IS_WINDOW_START = cast("pd.Timestamp", pd.Timestamp("2022-01-01", tz="UTC"))
#: In-Sample window end, EXCLUSIVE — the OOS boundary (2025-07 →) is
#: enforced by the tape builder; the logged run scope ends 2025-06.
IS_WINDOW_END = cast("pd.Timestamp", pd.Timestamp("2025-07-01", tz="UTC"))
#: The hypothesis's own literal (session spec step 3).
PF_ADOPT_THRESHOLD = 1.3

_REVIEW_SOURCE_URL = (
    "backtest://EXP-001/research-scope-assumption — offline replay only; "
    "human shariah licensing (E-C) remains mandatory before any paper "
    "trading (plan R8/§7.5)"
)

_NOTES = (
    "EXP-001 first full IS run (2022-01..2025-06, 8 §7.5 symbols). "
    "Declared replay policy (P1-5 report §8): sentiment NEUTRAL; "
    "adx/resistance absent; regime adjustment 0.0; mtf_aligned=False "
    "(confirmation gate always applies); ADV = the §7.5 floor "
    "(costs.slippage.adv_min_shares) because the IEX-only store cannot "
    "observe consolidated volume (conservative for size impact). "
    "Pooling: all symbols' trades chronologically on one equity curve "
    "whose base is reference_equity x n_symbols (the combined book of the "
    "independent per-symbol replays); periods_per_year = empirical trade "
    "frequency. Verdict rule: adopted iff pooled IS profit_factor >= "
    f"{PF_ADOPT_THRESHOLD}."
)


def _research_scope_review() -> GateReviewRecord:
    """The documented research-scope Shariah record (R8 — see module doc)."""
    return GateReviewRecord(
        status=REVIEW_APPROVED,
        next_review_due=cast("date", IS_WINDOW_END.date()),
        source_url=_REVIEW_SOURCE_URL,
    )


def _verdict(profit_factor: float | None) -> str:
    """The pre-declared mechanical rule (module docstring; unit-pinned)."""
    if profit_factor is None:
        return "rejected"
    if not math.isfinite(profit_factor):
        return "adopted"  # no losing trade — the hypothesis holds a fortiori
    return "adopted" if profit_factor >= PF_ADOPT_THRESHOLD else "rejected"


def is_symbols(cache: BarsCache) -> list[str]:
    """The cached §7.5 universe — discovered from the store, fail-closed."""
    root = cache.root / "5m"
    if not root.is_dir():
        raise ValueError("no 5m store directory — fail-closed")
    symbols = sorted(
        entry.name
        for entry in root.iterdir()
        if entry.is_dir() and entry.name.isupper()
    )
    if not symbols:
        raise ValueError("no cached symbols in the 5m store — fail-closed")
    return symbols


def _pooled_equity(pnls: Sequence[float], base: float) -> tuple[float, ...]:
    """One equity point per closed trade (chronological), base first."""
    curve: list[float] = [base]
    running = base
    for pnl in pnls:
        running += pnl
        curve.append(running)
    return tuple(curve)


def run_exp001(declaration: ExperimentDeclaration) -> ExperimentResult:
    """Build, replay, pool, report — and return the experiment result.

    Raises:
        ValueError: fail-closed when the live params fingerprint differs
            from the declared one (the run would not be the declared
            experiment) or when the store cannot serve the window.
    """
    params: Params = load_params()
    fingerprint = params_fingerprint(params)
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
            params,
            window_start=IS_WINDOW_START,
            window_end=IS_WINDOW_END,
            cache=cache,
        )
        # P1-5-R4 fidelity pin: EXP-001..003 played WITHOUT the live-mandated
        # EOD flatten (the discovered fidelity gap) — keep their replays
        # bit-exact; H1 (EXP-004) runs the flattened engine instead.
        result = run_backtest(
            strip.bars, params, review, adv_shares=adv_scenario, eod_flatten=False
        )
        for trade in result.trades:
            exit_ts = strip.bars.close_ts[trade.exit_fill.bar_index]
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
    # The pool's base is the COMBINED book: the engine replays each symbol
    # independently from reference_equity, so pooling n symbols' PnL onto
    # one curve requires the n x base — otherwise the curve represents an
    # impossible account and can cross zero (the first attempt failed
    # exactly there: equity[1074] = -0.83 on a single-symbol base; the
    # verdict rule below is base-invariant — PF reads the PnL book only).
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

    artifact_dir = (
        Path(__file__).resolve().parents[1] / "docs" / "agent-artifacts" / "P1-5"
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
        "declaration_fingerprint": declaration.params_fingerprint,
    }
    return ExperimentResult(
        verdict=_verdict(metrics_row.profit_factor),
        result_payload=payload,
        result_kind="is_result",
        report_path=recorded_path,
    )


# ─────────────────────────────────────────────────────────────────────────
# The EXP-001 orchestration — one canonical declaration, three phases.
#
# The host cannot reach the compose-internal postgres (FIX-A5: no
# published ports), so the run executes in two documented phases: the
# heavy compute on the TESTED host environment (the one the 40 green
# session tests pin), and the registry boundary inside the compose
# network (the db/README live-drill pattern of session P1-5). The
# FIX-C8 gate stays intact end-to-end: the declaration row exists
# BEFORE compute starts (phase 1), and the recording boundary
# re-verifies it (require_declaration) while the DB trigger enforces
# ``declared_at < completed_at`` — append-only, no updates anywhere.
# ─────────────────────────────────────────────────────────────────────────

EXP001_ID = "EXP-001"
#: The hypothesis verbatim from the session spec (plan §8, session 26,
#: step 3) — quoted, never paraphrased (H3).
EXP001_HYPOTHESIS = "الاستراتيجية كما هي تُظهر PF ≥ 1.3 داخل العينة"
EXP001_CHANGED_PARAM = "baseline"
EXP001_NEW_VALUE = (
    "params v0.9.0 as-is — the first full IS backtest, no parameter change"
)
EXP001_REASON = (
    "session P1-5 step 3: the first full IS run (2022-01..2025-06) under "
    "the current params, per the governing plan"
)

#: EXP-002 — the restatement under corrected lot attribution (P1-3-F1).
#: EXP-001's recorded data showed 575/575 impossible winners (exit above
#: the recorded entry) — a FIFO mispairing artifact; the totals are
#: pairing-invariant, so the restatement's falsifiable prediction is a
#: bit-identical curve and a 0% true win rate.
EXP002_ID = "EXP-002"
EXP002_HYPOTHESIS = (
    "بإسناد اللوت المصحح تبقى مجاميع الدفتر (المنحنى و CAGR و MaxDD وإجمالي "
    "pnl) بتّاً ك EXP-001، وينخفض معدل النجاح المسجل إلى 0%، ويبقى الحكم "
    "rejected"
)
EXP002_CHANGED_PARAM = "measurement.lot_attribution"
EXP002_OLD_VALUE = "fifo_pop_oldest_lot"
EXP002_NEW_VALUE = "specific_triggering_lot (P1-3-F1)"
EXP002_REASON = (
    "session P1-5-R1 diagnosis: EXP-001's per-trade attribution was "
    "mispaired whenever several lots were open; the restatement makes the "
    "per-trade metrics audit-grade before any rules revision"
)

#: EXP-003 — the COMPLETE strategy (entries + the restored smart exits).
#: P1-5-R1's diagnosis proved EXP-001/002 replayed a TRUNCATED strategy
#: (stop-only exits); this measures the strategy as-is, whole.
EXP003_ID = "EXP-003"
EXP003_HYPOTHESIS = (
    "الاستراتيجية الكاملة (بدخولها وخروجها الذكي) تُظهر PF ≥ 1.3 داخل العينة"
)
EXP003_CHANGED_PARAM = "strategy.exit_restoration"
EXP003_OLD_VALUE = "stop_only_exits (truncated replay)"
EXP003_NEW_VALUE = (
    "legacy smart-exit restored verbatim (P1-5-R2): profit gate 0.5% + "
    "six-signal score, exit_now >= 60"
)
EXP003_REASON = (
    "session P1-5-R2: restore the strategy's exit half (C2 fidelity) and "
    "re-measure on the same IS window before any parameter work"
)

#: One canonical declaration shape per experiment (R5 — single source);
#: an unknown id is refused (fail-closed).
_DECLARATIONS: dict[str, dict[str, str]] = {
    EXP001_ID: {
        "hypothesis": EXP001_HYPOTHESIS,
        "changed_param": EXP001_CHANGED_PARAM,
        "old_value": "",
        "new_value": EXP001_NEW_VALUE,
        "reason": EXP001_REASON,
    },
    EXP002_ID: {
        "hypothesis": EXP002_HYPOTHESIS,
        "changed_param": EXP002_CHANGED_PARAM,
        "old_value": EXP002_OLD_VALUE,
        "new_value": EXP002_NEW_VALUE,
        "reason": EXP002_REASON,
    },
    EXP003_ID: {
        "hypothesis": EXP003_HYPOTHESIS,
        "changed_param": EXP003_CHANGED_PARAM,
        "old_value": EXP003_OLD_VALUE,
        "new_value": EXP003_NEW_VALUE,
        "reason": EXP003_REASON,
    },
}


def _canonical_declaration(experiment_id: str = EXP001_ID) -> ExperimentDeclaration:
    """The single declaration shape every phase uses (R5 — one source)."""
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
        params_fingerprint=params_fingerprint(params),
        experiment_date=date.today(),
    )


def _result_file(experiment_id: str) -> Path:
    return (
        Path(__file__).resolve().parents[1]
        / "docs"
        / "agent-artifacts"
        / "P1-5"
        / f"{experiment_id}-result.json"
    )


def _declare(experiment_id: str = EXP001_ID) -> int:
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
    return experiments_main(argv, runner=run_exp001)


def _compute_output(experiment_id: str = EXP001_ID) -> int:
    """Phase 2 — the heavy compute on the tested host (no DB access)."""
    import json

    result = run_exp001(_canonical_declaration(experiment_id))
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


def _record(experiment_id: str = EXP001_ID) -> int:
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
    each with an optional experiment id (default EXP-001)."""
    import sys

    if argv is None:
        argv = sys.argv[1:]
    if argv and argv[0] in ("declare", "compute-output", "record"):
        experiment_id = (
            argv[1] if len(argv) > 1 and not argv[1].startswith("-") else EXP001_ID
        )
        if argv[0] == "declare":
            return _declare(experiment_id)
        if argv[0] == "compute-output":
            return _compute_output(experiment_id)
        return _record(experiment_id)
    from backtester.experiments import main as experiments_main

    return experiments_main(argv, runner=run_exp001)


if __name__ == "__main__":
    raise SystemExit(main())
