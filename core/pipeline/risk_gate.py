"""Fail-closed gate for every risk check in the decision pipeline (P0-6, FIX-A1).

Rule R2 (non-negotiable): ANY failure of ANY risk check — timeout,
connection drop, database error, or an exception nobody predicted — is a
classified REJECT, never an allowance and never a crash. The pipeline
logs the failure and keeps running (no trade for the symbol under
evaluation; other symbols and the next decision cycle are unaffected).

The legacy behaviour this module structurally replaces: the orchestrator
wrapper around the cooldown check (``agents/orchestrator/workflow.py:517-532``
— corrected live location per memory MEM-022; the governing documents cite
``:536-551``, which holds ``_check_correlation`` today) caught
``TimeoutException``/``HTTPError`` and answered "not blocked", letting
trading continue past a failed check. That semantics is deliberately NOT
ported: the pure cooldown kernel (``core/risk/cooldown.py``) and this gate
together make the new path fail closed by construction.

What gets wrapped (session step 1): every risk-check call — risk assess,
cooldown, correlation — must run through :func:`run_risk_check`, which
executes the check under a strict wall-clock timeout read from
``params.yaml`` (``pipeline.risk_check_timeout_ms``). The correlation
check does not exist in core yet (pipeline composition is P0-14); when it
lands it must call this same gate — that is the FIX-A1 structural
guarantee that no check can ever bypass it.

Fail-closed cooldown (session step 2): :func:`evaluate_cooldown` composes
the gate with the pure cooldown kernel and inverts the legacy semantics —
a failed or unreadable ``trade_cooldowns`` read means "a cooldown exists"
(symbol blocked), never free-to-enter.

Timeout mechanics: the check runs in a one-shot ``ThreadPoolExecutor``
worker (``max_workers=1``); the decision path waits at most
``timeout_s`` on ``future.result``. On timeout the abandoned worker keeps
running in the background — Python cannot kill a thread — and its result
is discarded; ``shutdown(wait=False, cancel_futures=True)`` guarantees the
decision path never blocks behind it. Accepted for paper mode; P0-14's
monitors will surface recurring timeout events.

Exception classification (each branch's decision is written inline, per
clean-code rule 4.3-4): ``TimeoutError`` (which since 3.11 also covers
``concurrent.futures.TimeoutError``) and ``OSError`` (which includes
``ConnectionError`` — socket/database transport failures) are classified
explicitly; a documented catch-all ``except Exception`` implements R2
verbatim — an incomprehensible failure in the decision path is a no-trade.
The catch-all is the R2 mandate itself, not a swallow: the failure is
classified, logged, and returned as a REJECT verdict.

Contract: the gate never raises for check failures (only for its own
misuse — non-positive timeout, empty check name); identical inputs with a
non-timing-out check always yield identical verdicts. The only
wall-clock dependence is the timeout measurement itself, inherent to any
deadline mechanism; the timeout value is fixed in params.yaml.
"""

from __future__ import annotations

import logging
import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import TYPE_CHECKING

from core.risk.cooldown import is_symbol_blocked, most_restrictive_record

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from concurrent.futures import Executor
    from datetime import datetime
    from logging import Logger

    from core.risk.cooldown import CooldownConfig, CooldownDecision, CooldownRecord

__all__ = [
    "COOLDOWN_STATE_UNAVAILABLE",
    "RISK_CHECK_UNAVAILABLE",
    "CooldownGateVerdict",
    "RiskCheckAvailable",
    "RiskCheckOutcome",
    "RiskCheckUnavailable",
    "evaluate_cooldown",
    "run_risk_check",
]

_LOG = logging.getLogger(__name__)
_LOG_EVENT = "risk_check_unavailable"

# Classified reject reason for a risk check that could not produce a
# verdict (session step 1). The cooldown-specific mapping lives in
# :func:`evaluate_cooldown` (session step 2).
RISK_CHECK_UNAVAILABLE = "RISK_CHECK_UNAVAILABLE"
# Cooldown gate state when the trade_cooldowns read/evaluation failed:
# treated as "a cooldown exists" — the inverse of the legacy behaviour.
COOLDOWN_STATE_UNAVAILABLE = "COOLDOWN_STATE_UNAVAILABLE"

# Log-hygiene bound (not a trading parameter — R5 governs trading
# constants): a verbose driver exception must not flood the log, and its
# head may incidentally carry connection material, so only a bounded
# one-line signature is ever emitted.
_SUMMARY_MAX_CHARS = 200


@dataclass(frozen=True)
class RiskCheckAvailable[T]:
    """The check completed: ``result`` is its own output, unchanged."""

    check_name: str
    result: T


@dataclass(frozen=True)
class RiskCheckUnavailable:
    """The check could not produce a verdict — REJECT, classified."""

    check_name: str
    reject_reason: str  # RISK_CHECK_UNAVAILABLE (the classified family)
    failure_kind: str  # "timeout" | "connection_error" | "unexpected_error"
    error_summary: str  # sanitized one-line signature for the audit trail


type RiskCheckOutcome[T] = RiskCheckAvailable[T] | RiskCheckUnavailable


@dataclass(frozen=True)
class CooldownGateVerdict:
    """Decision-level outcome of the cooldown gate.

    ``reason`` extends the legacy vocabulary (``cooldown_active`` /
    ``not_blocked``) with ``cooldown_state_unavailable`` — the fail-closed
    state the legacy wrapper never had.
    """

    blocked: bool
    reason: str
    unblocks_at: datetime | None
    error_summary: str | None  # set only for the unavailable state


def _sanitize_error_summary(exc: BaseException) -> str:
    """One-line, bounded signature of an exception for logs/audit.

    Newlines are collapsed and the message is capped so a multi-kilobyte
    driver error cannot flood the log.
    """
    text = " ".join(str(exc).split())
    if len(text) > _SUMMARY_MAX_CHARS:
        text = text[:_SUMMARY_MAX_CHARS] + "..."
    return f"{type(exc).__name__}: {text}"


def _reject_unavailable(
    log: Logger, check_name: str, failure_kind: str, exc: BaseException
) -> RiskCheckUnavailable:
    """Classify + log one failed check in a single place (R2)."""
    summary = _sanitize_error_summary(exc)
    log.error(
        "risk check unavailable — fail-closed REJECT "
        "(event=%s check=%s failure=%s error=%s)",
        _LOG_EVENT,
        check_name,
        failure_kind,
        summary,
    )
    return RiskCheckUnavailable(
        check_name=check_name,
        reject_reason=RISK_CHECK_UNAVAILABLE,
        failure_kind=failure_kind,
        error_summary=summary,
    )


def run_risk_check[T](
    check: Callable[[], T],
    *,
    check_name: str,
    timeout_s: float,
    executor: Executor | None = None,
    logger: Logger | None = None,
) -> RiskCheckOutcome[T]:
    """Run one risk check under a strict timeout — ANY failure is a REJECT.

    Args:
        check: Zero-argument callable performing the check (a pure kernel
            call, a DB read, a future adapter call — the gate is agnostic).
        check_name: Stable identifier for logs/audit (e.g. ``"risk_assess"``,
            ``"cooldown"``, ``"correlation"``).
        timeout_s: Strict deadline in seconds (from
            ``params.pipeline.risk_check_timeout_ms`` at composition time).
        executor: Optional shared executor (tests inject one); a one-shot
            single-worker pool is created per call by default.
        logger: Optional logger, test-injectable; defaults to
            this module's logger.

    Returns:
        :class:`RiskCheckAvailable` carrying the check's own output, or
        :class:`RiskCheckUnavailable` with the classified reject reason —
        never an exception for a check failure.

    Raises:
        ValueError: on gate misuse (empty ``check_name``, non-finite or
            non-positive ``timeout_s``) — a misconfigured gate must not
            silently run with a meaningless deadline.
    """
    if not check_name.strip():
        raise ValueError("check_name must be non-empty — fail-closed")
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError(f"timeout_s must be finite and > 0, got {timeout_s}")
    log = logger if logger is not None else _LOG
    pool: ThreadPoolExecutor | None = None
    if executor is None:
        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mats-risk-check")
        future = pool.submit(check)
    else:
        future = executor.submit(check)
    try:
        result = future.result(timeout=timeout_s)
    except TimeoutError as exc:
        # Decision: REJECT — a check that cannot answer within its deadline
        # cannot authorize a trade (R2). cancel() only prevents a queued
        # start; an already-running worker is abandoned (module docstring).
        future.cancel()
        verdict = _reject_unavailable(log, check_name, "timeout", exc)
    except OSError as exc:
        # Decision: REJECT — an unreachable data source (ConnectionError and
        # other transport/socket failures are OSError subclasses) is
        # incomprehensible state, never a green light (R2).
        future.cancel()
        verdict = _reject_unavailable(log, check_name, "connection_error", exc)
    except Exception as exc:
        # Decision: REJECT — any failure not understood in the decision path
        # is a no-trade (R2); classified, logged, never silent. This broad
        # except IS the R2 mandate, not a swallow.
        future.cancel()
        verdict = _reject_unavailable(log, check_name, "unexpected_error", exc)
    else:
        return RiskCheckAvailable(check_name=check_name, result=result)
    finally:
        if pool is not None:
            # wait=False: never block the decision path behind an abandoned
            # (timed-out) worker — see the timeout-mechanics note above.
            pool.shutdown(wait=False, cancel_futures=True)
    return verdict


def evaluate_cooldown[T](
    read_records: Callable[[], Sequence[CooldownRecord]],
    *,
    symbol: str,
    now: datetime,
    config: CooldownConfig,
    timeout_s: float,
    executor: Executor | None = None,
    logger: Logger | None = None,
) -> CooldownGateVerdict:
    """Cooldown gate with legacy-inverted failure semantics (session step 2).

    The ``trade_cooldowns`` read runs under :func:`run_risk_check`
    together with the pure evaluation (most-restrictive-record pick plus
    the block comparison) — at this boundary a data failure and a compute
    failure are indistinguishable, and both are unavailable.

    Args:
        read_records: Zero-argument callable returning the cooldown
            records for ``symbol`` (the P0-14 data adapter's duty; a test
            may inject anything).
        symbol: Symbol under evaluation (normalized by the pure kernel).
        now: Current aware instant — mandatory (C6: no internal clock).
        config: Cooldown window from ``params.yaml``.
        timeout_s: Strict deadline for the whole read+evaluate step.
        executor: Optional shared executor (tests inject one).
        logger: Optional logger, test-injectable.

    Returns:
        :class:`CooldownGateVerdict` — on success the pure decision passes
        through verbatim; on ANY failure the symbol stays blocked with
        reason ``cooldown_state_unavailable`` (a symbol whose cooldown
        state cannot be read is treated as if a cooldown exists — never as
        free-to-enter).
    """

    def _check() -> CooldownDecision:
        records = read_records()
        return is_symbol_blocked(most_restrictive_record(records), symbol, now)

    outcome = run_risk_check(
        _check,
        check_name="cooldown",
        timeout_s=timeout_s,
        executor=executor,
        logger=logger,
    )
    if isinstance(outcome, RiskCheckAvailable):
        decision = outcome.result
        return CooldownGateVerdict(
            blocked=decision.is_blocked,
            reason=decision.reason,
            unblocks_at=decision.unblocks_at,
            error_summary=None,
        )
    return CooldownGateVerdict(
        blocked=True,
        reason=COOLDOWN_STATE_UNAVAILABLE,
        unblocks_at=None,
        error_summary=outcome.error_summary,
    )
