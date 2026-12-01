"""P1-5-R3 repair-cycle gates — the frozen acceptance numbers (charter v1.0).

Every constant in this module quotes the owner-approved charter
``docs/agent-reports/CHARTER-P1-5-R3-repair-cycle.md`` (E-B branch A with the
pre-written auto-A->B stop rule). Nothing here may change without a new
owner-signed charter; the machinery is frozen by the charter's commit manifest.

Frozen numbers (charter text, do not tune):

- Attempt caps: 6 hypotheses max, N0 = 4 documented attempts at freeze time
  (EXP-001 ran twice, one aborted-and-documented; plus EXP-002, EXP-003).
- Timeline: 14 calendar days from freeze (D0); last IS submission closes at
  end of D12; D13-D14 are reserved for the single OOS opening, verdict and
  recording. No recorded verdict by end of D14 => branch B, automatically.
- IS gate (per hypothesis, net of costs): PF >= 1.3, DSR >= 0.95 (see
  ``backtester.dsr``), trade frequency >= 4.3/month <=> >= 181 trades over
  the 42-month window (2022-01..2025-06), and a pre-declared universe rule.
- Single-candidate rule: the OOS opens once, on the survivor with the
  highest DSR (ties: fewer trades, then smaller max drawdown). No Bonferroni
  path.
- OOS gate (net of costs): PF >= 1.3, n >= 30 trades, bootstrap 90% lower
  bound > 1.0 (10,000 resamples, fixed seed 20250701), and a 1.5x cost
  stress re-run with PF >= 1.0. The 1.5x stress scales the five rate
  constants (SEC fee, TAF per share, TAF cap, base spread, size impact);
  ``adv_min_shares`` is the calibration floor and does not scale.

The expected OOS trade count at the IS frequency floor is ~60 (14 months x
4.3) — a x2 margin over the n >= 30 minimum; a sub-frequency hypothesis is a
design rejection inside the IS gate, by construction.
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import numpy as np
from core.config.params import (
    Costs,
    Params,
    SellFees,
    Slippage,
    load_params,
    params_fingerprint,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

__all__ = [
    "ATTEMPTS_AT_FREEZE",
    "IS_DSR_MIN",
    "IS_MIN_TRADES",
    "IS_MONTHLY_TRADES_MIN",
    "IS_PF_MIN",
    "IS_WINDOW_MONTHS",
    "MAX_HYPOTHESES",
    "OOS_BOOTSTRAP_CONFIDENCE",
    "OOS_BOOTSTRAP_RESAMPLES",
    "OOS_BOOTSTRAP_SEED",
    "OOS_INFINITE_RESAMPLE_MAX_FRACTION",
    "OOS_MIN_TRADES",
    "OOS_PF_MIN",
    "OOS_STRESS_MULTIPLIER",
    "OOS_STRESS_PF_MIN",
    "SUBMISSIONS_CLOSE_DAY",
    "TIMELINE_DAYS",
    "BootstrapPF",
    "Candidate",
    "GateReport",
    "RuleCheck",
    "bootstrap_pf_lower_bound",
    "freeze_manifest",
    "is_gate",
    "oos_gate",
    "scale_costs_for_stress",
    "select_single_candidate",
    "sha256_file",
]

# ---------------------------------------------------------------------------
# Part 1 — the frozen caps and timeline (charter §5).
# ---------------------------------------------------------------------------

#: Hard ceiling on declared hypotheses for the whole repair cycle.
MAX_HYPOTHESES: int = 6

#: N at freeze: EXP-001 attempt 1 (aborted, documented) + attempt 2 +
#: EXP-002 + EXP-003. Every later documented IS run increments N.
ATTEMPTS_AT_FREEZE: int = 4

#: Hard calendar-day cap counted from freeze (D0). Expiry without a recorded
#: OOS verdict executes branch B automatically, without discussion.
TIMELINE_DAYS: int = 14

#: Last day (inclusive) on which an IS run may be submitted (D12).
SUBMISSIONS_CLOSE_DAY: int = 12

# ---------------------------------------------------------------------------
# Part 2 — the IS gate (charter §6).
# ---------------------------------------------------------------------------

IS_PF_MIN: float = 1.3
IS_DSR_MIN: float = 0.95
IS_MONTHLY_TRADES_MIN: float = 4.3

#: 2022-01 through 2025-06 inclusive, the frozen IS window.
IS_WINDOW_MONTHS: int = 42

#: Execution form of the frequency floor: ceil(4.3 * 42) = 181 trades.
IS_MIN_TRADES: int = 181

# ---------------------------------------------------------------------------
# Part 3 — the single OOS opening (charter §7-§8).
# ---------------------------------------------------------------------------

OOS_PF_MIN: float = 1.3
OOS_MIN_TRADES: int = 30
OOS_BOOTSTRAP_CONFIDENCE: float = 0.90
OOS_BOOTSTRAP_RESAMPLES: int = 10_000

#: Fixed and memorable: the first day of the OOS window.
OOS_BOOTSTRAP_SEED: int = 20250701

#: More than this fraction of resamples producing an infinite PF means the
#: loss side is too thin for a meaningful bound: evidence fails closed.
OOS_INFINITE_RESAMPLE_MAX_FRACTION: float = 0.05

OOS_STRESS_MULTIPLIER: float = 1.5
OOS_STRESS_PF_MIN: float = 1.0


@dataclass(frozen=True)
class RuleCheck:
    """One named acceptance rule with its observed-value detail."""

    rule: str
    passed: bool
    detail: str


@dataclass(frozen=True)
class GateReport:
    """The full rule-by-rule outcome of one gate stage."""

    stage: Literal["is", "oos"]
    checks: tuple[RuleCheck, ...]

    @property
    def passed(self) -> bool:
        return all(check.passed for check in self.checks)


@dataclass(frozen=True)
class Candidate:
    """An IS-gate survivor offered to the pre-declared selection rule."""

    experiment_id: str
    dsr: float
    trades: int
    max_drawdown: float  # engine convention: negative fraction


@dataclass(frozen=True)
class BootstrapPF:
    """Bootstrap outcome for the OOS PF lower bound."""

    lower_bound: float
    infinite_resample_fraction: float
    resamples: int


def _pf_check(rule: str, pf: float | None, minimum: float) -> RuleCheck:
    """A PF floor that treats None/NaN as failure and infinity as success."""
    if pf is None or math.isnan(pf):
        return RuleCheck(rule, False, f"PF={pf!r} (undefined) < {minimum}")
    passed = pf >= minimum
    rendered = "inf" if math.isinf(pf) else f"{pf:.4f}"
    return RuleCheck(rule, passed, f"PF={rendered} vs {minimum}")


def is_gate(*, pf: float | None, dsr: float, trades: int) -> GateReport:
    """The frozen IS gate for one hypothesis (net-of-cost PF, DSR, frequency).

    ``dsr`` is the value from ``backtester.dsr.deflated_sharpe_ratio`` with
    the mechanically-read N; a NaN DSR fails (fail-closed).
    """
    checks = (
        _pf_check("is_pf >= 1.3", pf, IS_PF_MIN),
        RuleCheck(
            "is_dsr >= 0.95",
            math.isfinite(dsr) and dsr >= IS_DSR_MIN,
            f"DSR={dsr!r} vs {IS_DSR_MIN} (N-deflated, NaN fails closed)",
        ),
        RuleCheck(
            f"is_trades >= {IS_MIN_TRADES}",
            trades >= IS_MIN_TRADES,
            f"trades={trades} vs {IS_MIN_TRADES} "
            f"({IS_MONTHLY_TRADES_MIN}/month over {IS_WINDOW_MONTHS} months)",
        ),
    )
    return GateReport(stage="is", checks=checks)


def select_single_candidate(candidates: Sequence[Candidate]) -> Candidate | None:
    """Highest DSR among the IS survivors; ties: fewer trades, then less drawdown.

    ``candidates`` are expected to have already passed :func:`is_gate`; a
    non-finite DSR entry is treated as ineligible (fail-closed). Returns
    ``None`` when no candidate remains — the charter then forbids opening the
    OOS (branch B directly).
    """
    eligible = [c for c in candidates if math.isfinite(c.dsr)]
    if not eligible:
        return None
    eligible.sort(key=lambda c: (-c.dsr, c.trades, -c.max_drawdown))
    return eligible[0]


def bootstrap_pf_lower_bound(
    pnls: Sequence[float],
    *,
    confidence: float = OOS_BOOTSTRAP_CONFIDENCE,
    resamples: int = OOS_BOOTSTRAP_RESAMPLES,
    seed: int = OOS_BOOTSTRAP_SEED,
) -> BootstrapPF:
    """Resample the per-trade PnL series; PF lower bound at 1 - confidence.

    Deterministic for a fixed seed. Fail-closed edges: fewer than two trades,
    a non-finite PnL, or > 5% of resamples with an infinite PF (no losing
    side in the draw) all return ``nan`` for the bound.
    """
    arr = np.asarray(pnls, dtype=float)
    if not bool(np.isfinite(arr).all()):
        raise ValueError("PnL series contains non-finite values")
    if arr.size < 2:
        return BootstrapPF(math.nan, 1.0, resamples)

    rng = np.random.default_rng(seed)
    draws = rng.choice(arr, size=(resamples, arr.size), replace=True)
    gains = np.where(draws > 0.0, draws, 0.0).sum(axis=1)
    losses = -np.where(draws < 0.0, draws, 0.0).sum(axis=1)
    has_loss = losses > 0.0
    pf = np.where(has_loss, gains / np.where(has_loss, losses, 1.0), np.inf)

    infinite_fraction = float((~has_loss).mean())
    finite_count = int(np.isfinite(pf).sum())
    if infinite_fraction > OOS_INFINITE_RESAMPLE_MAX_FRACTION or finite_count == 0:
        return BootstrapPF(math.nan, infinite_fraction, resamples)

    lower = float(np.quantile(pf, 1.0 - confidence))
    return BootstrapPF(lower, infinite_fraction, resamples)


def oos_gate(
    *,
    pf: float | None,
    trades: int,
    bootstrap: BootstrapPF,
    stress_pf: float | None,
) -> GateReport:
    """The frozen OOS gate — the one and only holdout verdict (charter §8)."""
    bound = bootstrap.lower_bound
    bootstrap_detail = f"lower90={bound!r} vs 1.0 (strict)"
    if not math.isfinite(bound) and bootstrap.infinite_resample_fraction > (
        OOS_INFINITE_RESAMPLE_MAX_FRACTION
    ):
        bootstrap_detail += (
            f" — fail-closed: {bootstrap.infinite_resample_fraction:.3f} of "
            "resamples had no losing side"
        )
    checks = (
        _pf_check("oos_pf >= 1.3", pf, OOS_PF_MIN),
        RuleCheck(
            f"oos_trades >= {OOS_MIN_TRADES}",
            trades >= OOS_MIN_TRADES,
            f"trades={trades} vs {OOS_MIN_TRADES}",
        ),
        RuleCheck(
            "oos_bootstrap_lower90 > 1.0",
            math.isfinite(bound) and bound > 1.0,
            bootstrap_detail,
        ),
        _pf_check("oos_stress_1.5x_pf >= 1.0", stress_pf, OOS_STRESS_PF_MIN),
    )
    return GateReport(stage="oos", checks=checks)


def scale_costs_for_stress(
    params: Params, multiplier: float = OOS_STRESS_MULTIPLIER
) -> Params:
    """The 1.5x cost-stress variant of a params tree (runtime-only, never saved).

    Scales the five rate constants; ``adv_min_shares`` (the calibration floor
    the model refuses names below) is deliberately unchanged — charter note.
    """
    if multiplier < 1.0:
        raise ValueError("stress multiplier must be >= 1.0 (down-scaling is banned)")
    costs = params.costs
    scaled = Costs(
        sell_fees=SellFees(
            sec_fee_per_million=costs.sell_fees.sec_fee_per_million * multiplier,
            taf_per_share=costs.sell_fees.taf_per_share * multiplier,
            taf_max_per_order=costs.sell_fees.taf_max_per_order * multiplier,
        ),
        slippage=Slippage(
            base_spread_bps=costs.slippage.base_spread_bps * multiplier,
            k_size_impact=costs.slippage.k_size_impact * multiplier,
            adv_min_shares=costs.slippage.adv_min_shares,
        ),
    )
    return params.model_copy(update={"costs": scaled})


# ---------------------------------------------------------------------------
# Part 4 — the freeze manifest (charter §12).
# ---------------------------------------------------------------------------


def sha256_file(path: Path) -> str:
    """Streaming sha256 of one file (chunked, no full-file RAM load)."""
    digest = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def freeze_manifest(
    repo_root: Path,
    *,
    symbols: Iterable[str],
    params_fingerprint_value: str,
    oos_years: Sequence[int] = (2025, 2026),
    timeframe: str = "5m",
) -> dict[str, object]:
    """Hash every OOS-bearing cache file + record the params fingerprint.

    The code commit SHA and frozen-at timestamp are appended by the CLI at
    freeze time (after the machinery commit — the manifest must pin an
    existing commit). Missing (symbol, year) partitions are a hard error:
    a freeze over incomplete OOS data is invalid (fail-closed).
    """
    missing: list[str] = []
    files: dict[str, str] = {}
    bars_root = repo_root / "data" / "cache" / "bars"
    for symbol in symbols:
        for year in oos_years:
            path = bars_root / timeframe / symbol.upper() / f"{year}.parquet"
            if not path.is_file():
                missing.append(str(path))
                continue
            files[f"{timeframe}/{symbol.upper()}/{year}.parquet"] = sha256_file(path)
    if missing:
        raise FileNotFoundError(
            "freeze refuses an incomplete OOS data store; missing: "
            + ", ".join(missing)
        )
    return {
        "kind": "P1-5-R3-freeze-manifest",
        "timeframe": timeframe,
        "oos_years": sorted(oos_years),
        "data_files": dict(sorted(files.items())),
        "params_fingerprint": params_fingerprint_value,
        "code_commit_sha": None,
        "frozen_at_utc": None,
    }


def _cli(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backtester.cycle_gates",
        description="P1-5-R3 frozen machinery CLI (charter §12).",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    manifest = sub.add_parser(
        "freeze-manifest", help="write the freeze manifest for the OOS store"
    )
    manifest.add_argument(
        "--repo-root", type=Path, default=Path(__file__).resolve().parents[1]
    )
    manifest.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)

    if args.command != "freeze-manifest":  # pragma: no cover - argparse guards this
        parser.error(f"unknown command: {args.command}")

    repo_root: Path = args.repo_root
    dirty = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=no"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    if dirty:
        raise RuntimeError(
            "freeze refuses a dirty tracked tree; commit the machinery first:\n" + dirty
        )

    head = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()

    bars_root = repo_root / "data" / "cache" / "bars" / "5m"
    symbols = sorted(entry.name for entry in bars_root.iterdir() if entry.is_dir())

    params = load_params(repo_root / "params.yaml")
    record = freeze_manifest(
        repo_root,
        symbols=symbols,
        params_fingerprint_value=params_fingerprint(params),
    )
    record["code_commit_sha"] = head
    record["frozen_at_utc"] = datetime.now(UTC).isoformat()

    out: Path = args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(f"freeze manifest written: {out}")
    print(f"code_commit_sha={head}")
    print(f"params_fingerprint={record['params_fingerprint']}")
    print(f"data_files={len(record['data_files'])}")  # type: ignore[arg-type]
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised via subprocess
    raise SystemExit(_cli())
