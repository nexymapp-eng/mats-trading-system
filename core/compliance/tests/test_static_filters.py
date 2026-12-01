"""Tests for the pure static Shariah screens (P0-12, step 1).

The port must be semantically verbatim against the legacy
``agents/shariah_compliance/criteria.py::check_haram_sector``: exact sector
match → exact industry match → industry substrings → sector substrings,
case-insensitive, first hit wins with its documented reason.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from core.compliance.static_filters import screen_static

if TYPE_CHECKING:
    from core.config.params import StaticScreens


def test_exact_sector_hit_is_rejected(screens: StaticScreens) -> None:
    result = screen_static("Financial Services", None, screens)
    assert result.haram is True
    assert result.reason == "Conventional Banking & Insurance"


def test_exact_industry_hit_conventional_bank(screens: StaticScreens) -> None:
    result = screen_static("Financial Services", "Banks—Diversified", screens)
    assert result.haram is True
    assert result.reason == "Conventional Banking & Insurance"


def test_match_is_case_insensitive_and_strips(screens: StaticScreens) -> None:
    result = screen_static(None, "  banks—regional ", screens)
    assert result.haram is True
    assert result.reason == "Conventional Banking & Insurance"


def test_industry_substring_hit(screens: StaticScreens) -> None:
    result = screen_static("Technology", "Regional Banking Services", screens)
    assert result.haram is True
    assert result.reason == "Conventional Banking"


def test_sector_substring_hit(screens: StaticScreens) -> None:
    result = screen_static("Casino Resorts Group", None, screens)
    assert result.haram is True
    assert result.reason == "Gambling"


def test_alcohol_industry_exact(screens: StaticScreens) -> None:
    result = screen_static("Consumer Defensive", "Beverages—Brewers", screens)
    assert result.haram is True
    assert result.reason == "Alcohol (Breweries, Distillers, Wineries)"


def test_alcohol_substring_brew(screens: StaticScreens) -> None:
    result = screen_static(None, "Craft Brewing Company", screens)
    assert result.haram is True
    assert result.reason == "Alcohol"


def test_pork_substring(screens: StaticScreens) -> None:
    result = screen_static(None, "Pork Processing Plant", screens)
    assert result.haram is True
    assert result.reason == "Pork-related"


def test_exact_industry_beats_substring_category(screens: StaticScreens) -> None:
    """Precedence proof: the exact industry map wins over the substring
    pass even when both would match (legacy order preserved)."""
    result = screen_static(None, "Insurance Brokers", screens)
    assert result.haram is True
    assert result.reason == "Conventional Banking & Insurance"


def test_exact_sector_beats_industry_substring(screens: StaticScreens) -> None:
    result = screen_static("Financial Services", "Software", screens)
    assert result.haram is True
    assert result.reason == "Conventional Banking & Insurance"


def test_clean_universe_symbols_pass(screens: StaticScreens) -> None:
    """The §7.5 candidates' real industry/sector shapes must pass the
    static screen (they reach the gate via the human-review path)."""
    clean_pairs = [
        ("Technology", "Consumer Electronics"),  # AAPL
        ("Technology", "Software—Infrastructure"),  # MSFT
        ("Technology", "Semiconductors"),  # NVDA / AMD
        ("Energy", "Oil & Gas Integrated"),  # XOM / CVX
        ("Consumer Defensive", "Beverages—Non-Alcoholic"),  # KO / PEP
    ]
    for sector, industry in clean_pairs:
        result = screen_static(sector, industry, screens)
        assert result.haram is False, (sector, industry, result.reason)
        assert result.reason is None


def test_blank_and_none_inputs_pass(screens: StaticScreens) -> None:
    for sector, industry in ((None, None), ("", ""), ("  ", "  ")):
        result = screen_static(sector, industry, screens)
        assert result.haram is False
        assert result.reason is None


def test_screen_is_deterministic(screens: StaticScreens) -> None:
    first = screen_static("Energy", "Oil & Gas Integrated", screens)
    second = screen_static("Energy", "Oil & Gas Integrated", screens)
    assert first == second
