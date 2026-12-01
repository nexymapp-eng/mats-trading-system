"""Shared fixtures for the core/compliance test package (P0-12)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from core.config.params import DEFAULT_PARAMS_PATH, load_params

if TYPE_CHECKING:
    from core.config.params import StaticScreens


@pytest.fixture
def screens() -> StaticScreens:
    """The real static screens from the repository params.yaml.

    Loading the governing file (not a hand-built copy) proves the R5
    wiring: the gate screens exactly what params declares.
    """
    return load_params(DEFAULT_PARAMS_PATH).compliance.shariah_gate.static_screens
