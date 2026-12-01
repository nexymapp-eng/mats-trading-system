"""Pure static Shariah screens (session P0-12, step 1).

Port of the legacy auto-filters from ``agents/shariah_compliance/criteria.py``
— specifically ``check_haram_sector`` (:96-137) — into the core stack with
the lists themselves moved to ``params.yaml``
(``compliance.shariah_gate.static_screens``) per R5: the legacy module-level
globals are NOT read, every list arrives as an argument.

Matching semantics, verbatim from the legacy function:

1. exact (case-insensitive) sector match against ``haram_sectors``;
2. exact (case-insensitive) industry match against ``haram_industries``;
3. substring match of every ``haram_industry_substrings`` entry against the
   industry string;
4. same substring pass against the sector string.

The first hit wins and carries its documented reason; no hit is a pass.
Blank/None inputs pass (nothing to screen — the classification then falls
to the human-review path, R8).

Deliberately NOT ported (documented decision, report §6): the legacy
``KNOWN_HALAL_STOCKS`` bypass. A "known halal" convenience list would open
the decision path without a documented human approval in
``shariah_reviews`` — structurally contradicting R8 (unclassified =
blocked). Under the human gate every symbol reaches ``approved`` only
through a recorded review, so the bypass has no role to play; a false
static rejection of a genuinely compliant name is handled by the human
reviewer documenting it, not by an automated exception.

Purity: no I/O of any kind — the screens are data-driven and the function
is deterministic (same inputs → same verdict, C6). The substring vocabulary
is the legacy one kept verbatim (including quirks such as ``bank`` /
``adult``); any future false positive is a documented experiment (R10),
not an in-place edit.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.config.params import StaticScreens

__all__ = ["StaticScreenResult", "screen_static"]


@dataclass(frozen=True)
class StaticScreenResult:
    """Outcome of one static screen pass.

    ``haram=True`` is a PERMANENT rejection class (§7.5 static list):
    ``core/compliance/gate.py`` treats it as terminal — no approval row can
    lift it. ``reason`` is the documented category from params
    (e.g. "Conventional Banking & Insurance").
    """

    haram: bool
    reason: str | None


def screen_static(
    sector: str | None, industry: str | None, screens: StaticScreens
) -> StaticScreenResult:
    """Screen sector/industry names against the static haram lists.

    Args:
        sector: Sector string as reported by the market-data source, or
            None when unavailable (pass-through).
        industry: Industry string as reported by the market-data source,
            or None when unavailable (pass-through).
        screens: The static lists from
            ``params.compliance.shariah_gate.static_screens``.

    Returns:
        :class:`StaticScreenResult` — the first match in the legacy
        precedence order (sector exact → industry exact → industry
        substrings → sector substrings) wins; ``(haram=False, reason=None)``
        when nothing matches or both inputs are blank.
    """
    sector_lower = sector.lower().strip() if sector else ""
    industry_lower = industry.lower().strip() if industry else ""

    if sector:
        for name, reason in screens.haram_sectors.items():
            if name.lower() == sector_lower:
                return StaticScreenResult(haram=True, reason=reason)

    if industry:
        for name, reason in screens.haram_industries.items():
            if name.lower() == industry_lower:
                return StaticScreenResult(haram=True, reason=reason)

    if industry_lower:
        for entry in screens.haram_industry_substrings:
            if entry.substring.lower() in industry_lower:
                return StaticScreenResult(haram=True, reason=entry.reason)

    if sector_lower:
        for entry in screens.haram_industry_substrings:
            if entry.substring.lower() in sector_lower:
                return StaticScreenResult(haram=True, reason=entry.reason)

    return StaticScreenResult(haram=False, reason=None)
