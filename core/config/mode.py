"""The governing ``PAPER_MODE`` — boot-time mode resolution (P0-14, step 4).

The kernel boots from ONE governing switch: ``params.mode.paper_mode``
(the ``PAPER_MODE`` the session spec names), validated by the params
loader (R1: locked to true). This module resolves that switch against
the environment BEFORE the kernel starts and classifies every conflict.

The dead legacy read ``PAPER_TRADING_MODE`` (``shared/config.py:105``) had
zero consumers in code (grep-verified in this session); its one legacy
doc-test pins only the default. This module therefore does not edit the
legacy constant — it ENFORCES the mode contract instead: an explicit
legacy ``PAPER_TRADING_MODE=false`` in the environment contradicts the
governing params switch, and boot refuses (the session criterion:
«رفض الإقلاع عند تعارض»). Unset or true-ish legacy values are inert —
the governing switch alone decides (single source of truth, R5).

Determinism (C6): pure functions over (params, environment mapping) —
no clock, no randomness, no I/O.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

    from core.config.params import Params

__all__ = [
    "GOVERNING_SWITCH",
    "LEGACY_ENV_VAR",
    "MODE_CONFLICT_LEGACY_FALSE",
    "MODE_CONFLICT_PARAMS_FALSE",
    "MODE_NOTE_LEGACY_INERT",
    "ModeConflictError",
    "ModeDecision",
    "resolve_paper_mode",
]

# The governing switch lives in params.yaml (R5) — the env var of the same
# intent is documented for operators but is NOT a source of truth.
GOVERNING_SWITCH = "PAPER_MODE"

# The dead legacy variable name — read ONLY to detect a contradicting
# environment, never to decide the mode.
LEGACY_ENV_VAR = "PAPER_TRADING_MODE"

# Classified conflict reasons (audit-trail discipline, same taxonomy
# style as the fail-closed gates).
MODE_CONFLICT_PARAMS_FALSE = "params_paper_mode_false"
MODE_CONFLICT_LEGACY_FALSE = "legacy_paper_trading_mode_false"

# Advisory note for an inert legacy value (E-D style transparency, no
# conflict — the governing switch decides alone).
MODE_NOTE_LEGACY_INERT = "legacy_paper_trading_mode_present_but_inert"

_TRUE_TOKENS = frozenset({"1", "true", "yes", "on"})
_FALSE_TOKENS = frozenset({"0", "false", "no", "off"})


class ModeConflictError(Exception):
    """Boot-time mode conflict — the kernel MUST refuse to start (R1).

    Carries a classified ``reason`` so the refusal is auditable, never a
    generic crash.
    """

    def __init__(self, reason: str, detail: str) -> None:
        self.reason = reason
        super().__init__(f"{reason}: {detail}")


@dataclass(frozen=True)
class ModeDecision:
    """Outcome of boot-time mode resolution.

    ``legacy_parsed`` is the parsed legacy env value, or ``None`` when the
    variable is unset/unparseable; ``note`` carries the inert-legacy
    advisory when one applies.
    """

    paper_mode: bool
    legacy_value: str | None
    legacy_parsed: bool | None
    note: str | None


def _parse_env_bool(raw: str | None) -> bool | None:
    """Parse an env boolean; ``None`` for unset or unparseable values."""
    if raw is None:
        return None
    token = raw.strip().lower()
    if token in _TRUE_TOKENS:
        return True
    if token in _FALSE_TOKENS:
        return False
    return None


def resolve_paper_mode(
    params: Params,
    *,
    environ: Mapping[str, str] | None = None,
    legacy_value: str | None = None,
) -> ModeDecision:
    """Resolve the governing mode switch against the legacy env variable.

    Args:
        params: Validated params tree — ``params.mode.paper_mode`` is the
            sole deciding input (already R1-locked by the loader).
        environ: Environment mapping to inspect (defaults to
            ``os.environ``); tests inject mappings — C6, no process state.
        legacy_value: Direct injection of the legacy raw value (highest
            precedence, for tests); ``None`` falls back to ``environ``.

    Returns:
        :class:`ModeDecision` describing the resolved mode.

    Raises:
        ModeConflictError: on any contradiction — a ``false`` governing
            switch (unreachable through the loader, kept for direct
            construction) or an explicit legacy ``false``.
    """
    paper_mode = params.mode.paper_mode
    if not paper_mode:
        # Unreachable via load_params (R1 validator); guard for direct
        # construction so the invariant cannot be bypassed (fail-closed).
        raise ModeConflictError(
            MODE_CONFLICT_PARAMS_FALSE,
            "params.mode.paper_mode=false — R1 forbids non-paper operation",
        )

    if legacy_value is not None:
        legacy_raw: str | None = legacy_value
    else:
        source = os.environ if environ is None else environ
        legacy_raw = source.get(LEGACY_ENV_VAR)

    legacy_parsed = _parse_env_bool(legacy_raw)
    if legacy_parsed is False:
        # An explicit legacy contradiction is a configuration error, not a
        # silent override: boot refuses and the operator fixes the env.
        raise ModeConflictError(
            MODE_CONFLICT_LEGACY_FALSE,
            f"{LEGACY_ENV_VAR}=false contradicts the governing "
            f"{GOVERNING_SWITCH}=true (params.mode.paper_mode) — remove the "
            "legacy variable or fix it before booting",
        )

    note = MODE_NOTE_LEGACY_INERT if legacy_raw is not None else None
    return ModeDecision(
        paper_mode=paper_mode,
        legacy_value=legacy_raw,
        legacy_parsed=legacy_parsed,
        note=note,
    )
