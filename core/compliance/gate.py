"""Fail-closed Shariah gate — R8: unclassified means blocked (P0-12).

Constitution R8 (non-negotiable): no symbol trades — not even on paper —
before a documented human approval in ``shariah_reviews``. "Unclassified =
blocked" is a structural rule, not a setting: every outcome that is not a
current human approval is a BLOCK with a classified reason, and any
failure to determine the state is a BLOCK too (R2, the same fail-closed
mandate ``core/pipeline/risk_gate.py`` enforces for risk checks).

Pipeline position (mandated composition, ``core/pipeline/__init__.py``:
``signal, validate, shariah_gate, risk, size, execute, journal`` — built in
P0-14): this gate is called BEFORE risk and sizing. Its blocking contract
is what that composition relies on: a blocked verdict means the rest of
the pipeline never runs for the symbol. The call-order proof lives in
``core/compliance/tests/test_gate.py`` (spy callables: after a block, the
risk/sizing stand-ins are never invoked).

Verdict precedence (first match decides):

1. **Static ban** — when sector/industry metadata is supplied and
   :func:`core.compliance.static_filters.screen_static` matches, the
   rejection is TERMINAL (§7.5 static list): even an ``approved`` row
   cannot lift it, so the approval read is never attempted.
2. **Approval read** — the ``shariah_reviews`` row (via the injected
   ``read_review`` callable, scoped by the caller to this symbol) must say
   ``approved`` AND ``next_review_due`` must not have passed
   (``today <= next_review_due``; a due-or-future date is still valid,
   §11.1 re-review horizon). Anything else — no row (unclassified),
   ``rejected``, ``needs_review``, an expired approval, or a status the
   schema CHECK should never have let through — is a classified BLOCK.

Fail-closed mechanics: both the static screen and the approval read run
through :func:`core.pipeline.risk_gate.run_risk_check` — a timeout,
connection drop, or any incomprehensible failure becomes
``shariah_state_unavailable`` (BLOCK), never an allowance and never a
crash. A screen that cannot answer must never open the path (R2).

Purity/clock (C6): the gate performs no I/O itself — the DB read is the
injected callable and the calendar date is the injected ``today``;
identical inputs yield identical verdicts.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from core.compliance.static_filters import screen_static
from core.pipeline.risk_gate import RiskCheckUnavailable, run_risk_check

if TYPE_CHECKING:
    from collections.abc import Callable
    from concurrent.futures import Executor
    from datetime import date
    from logging import Logger

    from core.config.params import StaticScreens

__all__ = [
    "BLOCK_NEEDS_REVIEW",
    "BLOCK_REJECTED",
    "BLOCK_REVIEW_EXPIRED",
    "BLOCK_STATE_UNAVAILABLE",
    "BLOCK_STATIC_BAN",
    "BLOCK_STATUS_UNKNOWN",
    "BLOCK_UNCLASSIFIED",
    "GATE_ALLOWED",
    "REVIEW_APPROVED",
    "REVIEW_PENDING",
    "REVIEW_REJECTED",
    "GateReviewRecord",
    "GateVerdict",
    "gate",
]

# Status literals — the §14.3 CHECK domain, mirrored verbatim (H3).
REVIEW_APPROVED = "approved"
REVIEW_REJECTED = "rejected"
REVIEW_PENDING = "needs_review"

# Classified verdict reasons (every BLOCK carries exactly one — an
# unclassified rejection is a defect, same taxonomy discipline as P0-6).
GATE_ALLOWED = "shariah_approved"
BLOCK_UNCLASSIFIED = "shariah_unclassified"  # no review row at all
BLOCK_REJECTED = "shariah_rejected"  # review row says rejected
BLOCK_NEEDS_REVIEW = "shariah_needs_review"  # row awaiting human review
BLOCK_REVIEW_EXPIRED = "shariah_review_expired"  # approved but past due date
BLOCK_STATIC_BAN = "shariah_static_ban"  # §7.5 static list — terminal
BLOCK_STATE_UNAVAILABLE = "shariah_state_unavailable"  # read failed (R2)
BLOCK_STATUS_UNKNOWN = "shariah_status_unknown"  # outside the CHECK domain


@dataclass(frozen=True)
class GateReviewRecord:
    """Minimal view of one ``shariah_reviews`` row the gate needs.

    Built by the caller's adapter (P0-14 wires the DB read; tests inject
    records directly). The callable is scoped to one symbol by
    construction — the gate evaluates the row it is handed for the symbol
    it was asked about.
    """

    status: str
    next_review_due: date
    source_url: str  # documented-evidence pointer (§11.1: source + reviewer)


@dataclass(frozen=True)
class GateVerdict:
    """Decision-level outcome of the Shariah gate.

    ``reason`` is always a classified constant from this module.
    ``detail`` carries the static-ban category or the expiry date for
    diagnostics; ``source_url`` surfaces the review's evidence pointer for
    rejected/allowed outcomes; ``error_summary`` is set only for the
    unavailable state.
    """

    symbol: str  # normalized (upper-case, stripped)
    allowed: bool
    reason: str
    detail: str | None = None
    source_url: str | None = None
    error_summary: str | None = None


def _blocked(
    symbol: str,
    reason: str,
    *,
    detail: str | None = None,
    source_url: str | None = None,
    error_summary: str | None = None,
) -> GateVerdict:
    return GateVerdict(
        symbol=symbol,
        allowed=False,
        reason=reason,
        detail=detail,
        source_url=source_url,
        error_summary=error_summary,
    )


def gate(
    symbol: str,
    *,
    read_review: Callable[[], GateReviewRecord | None],
    today: date,
    timeout_s: float,
    screens: StaticScreens,
    sector: str | None = None,
    industry: str | None = None,
    executor: Executor | None = None,
    logger: Logger | None = None,
) -> GateVerdict:
    """Decide whether ``symbol`` may proceed past the Shariah gate.

    Args:
        symbol: Symbol under evaluation; normalized (stripped, upper-case)
            before any verdict. Empty/blank is caller misuse (ValueError).
        read_review: Zero-argument callable returning this symbol's
            ``shariah_reviews`` row mapped to :class:`GateReviewRecord`, or
            None when the symbol has no row (unclassified). Any failure it
            raises is absorbed by the fail-closed wrapper (R2).
        today: The calendar date the validity check runs against
            (injected — C6: no internal clock).
        timeout_s: Strict deadline for EACH wrapped step (static screen,
            approval read); from ``params.pipeline.risk_check_timeout_ms``
            at composition time.
        screens: Static haram lists from
            ``params.compliance.shariah_gate.static_screens``.
        sector: Optional sector metadata for the static screen (pass when
            the scanner has it; a hit is a TERMINAL rejection).
        industry: Optional industry metadata for the static screen.
        executor: Optional shared executor (tests inject one).
        logger: Optional logger, test-injectable; passed through to the
            fail-closed wrapper.

    Returns:
        :class:`GateVerdict` — ``allowed=True`` only for a current human
        approval; every other outcome is a classified BLOCK. Never raises
        for check failures (only for caller misuse).
    """
    normalized = symbol.strip().upper()
    if not normalized:
        raise ValueError("symbol must be non-empty — fail-closed")

    # Step 1 — static screen (terminal). A match rejects permanently with
    # its documented category; the approval read is never attempted, so no
    # row — not even an approved one — can lift the static ban.
    screen_outcome = run_risk_check(
        lambda: screen_static(sector, industry, screens),
        check_name="shariah_static_screen",
        timeout_s=timeout_s,
        executor=executor,
        logger=logger,
    )
    if isinstance(screen_outcome, RiskCheckUnavailable):
        # Decision: BLOCK — a screen that cannot answer must never allow (R2).
        return _blocked(
            normalized,
            BLOCK_STATE_UNAVAILABLE,
            error_summary=screen_outcome.error_summary,
        )
    if screen_outcome.result.haram:
        return _blocked(
            normalized, BLOCK_STATIC_BAN, detail=screen_outcome.result.reason
        )

    # Step 2 — the approval read (R8: the human gate, backed by the table).
    review_outcome = run_risk_check(
        read_review,
        check_name="shariah_review",
        timeout_s=timeout_s,
        executor=executor,
        logger=logger,
    )
    if isinstance(review_outcome, RiskCheckUnavailable):
        # Decision: BLOCK — an unreadable approval state is not a green
        # light; classified, logged by the wrapper, never silent (R2).
        return _blocked(
            normalized,
            BLOCK_STATE_UNAVAILABLE,
            error_summary=review_outcome.error_summary,
        )
    review = review_outcome.result
    if review is None:
        # R8 verbatim: unclassified = blocked, before anything else runs.
        return _blocked(normalized, BLOCK_UNCLASSIFIED)
    if review.status == REVIEW_APPROVED:
        if today <= review.next_review_due:
            # The re-review horizon (§11.1) has not passed — still valid.
            return GateVerdict(
                symbol=normalized,
                allowed=True,
                reason=GATE_ALLOWED,
                source_url=review.source_url,
            )
        return _blocked(
            normalized,
            BLOCK_REVIEW_EXPIRED,
            detail=f"next_review_due={review.next_review_due.isoformat()}",
            source_url=review.source_url,
        )
    if review.status == REVIEW_REJECTED:
        return _blocked(normalized, BLOCK_REJECTED, source_url=review.source_url)
    if review.status == REVIEW_PENDING:
        return _blocked(normalized, BLOCK_NEEDS_REVIEW)
    # Defense in depth: the schema CHECK makes this unreachable; if a row
    # ever carries a status outside the §14.3 domain, the gate stays shut.
    return _blocked(normalized, BLOCK_STATUS_UNKNOWN, detail=review.status)
