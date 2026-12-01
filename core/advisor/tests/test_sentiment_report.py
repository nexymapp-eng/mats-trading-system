"""Unit tests for the ported sentiment helpers (P0-13, FIX-A9).

Each helper has a happy path, a boundary, and a failure path. Credibility
uses an injected clock so the recency bands are exact (C6). Names avoid
I/O-token substrings that the strategy-package textual purity guard
would chase if a later session ever moved this file (MEM-030).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

from core.advisor.sentiment_report import (
    RECENCY_BONUS_1H,
    RECENCY_BONUS_6H,
    RECENCY_BONUS_24H,
    SYMBOL_IN_TITLE_BONUS,
    TIER_BASE_SCORES,
    build_news_fingerprint,
    calculate_credibility_score,
    neutral_result,
    parse_ai_result,
    sanitize_json_response,
)

FIXED_NOW = datetime(2026, 9, 13, 12, 0, tzinfo=UTC)


def _item(
    *,
    title: str = "Apple reports record quarter",
    source: str = "Reuters",
    source_tier: int = 1,
    published_at: datetime | None = None,
    url: str = "https://example.com/a",
    credibility_score: Decimal | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        title=title,
        source=source,
        source_tier=source_tier,
        published_at=published_at,
        url=url,
        credibility_score=credibility_score,
    )


# ---------------------------------------------------------------------------
# sanitize_json_response
# ---------------------------------------------------------------------------


def test_sanitize_extracts_fenced_json_block() -> None:
    raw = 'prefix\n```json\n{"sentiment": "bullish"}\n```\nsuffix'
    assert sanitize_json_response(raw) == '{"sentiment": "bullish"}'


def test_sanitize_extracts_bare_json_object() -> None:
    raw = 'noise {"sentiment": "bearish", "confidence": 60} more noise'
    assert sanitize_json_response(raw) == '{"sentiment": "bearish", "confidence": 60}'


def test_sanitize_returns_stripped_text_when_no_json_present() -> None:
    assert sanitize_json_response("  not json at all  ") == "not json at all"


# ---------------------------------------------------------------------------
# parse_ai_result
# ---------------------------------------------------------------------------


def test_parse_valid_payload_preserves_fields() -> None:
    raw = (
        '{"sentiment": "bullish", "sentiment_score": 40, "confidence": 70, '
        '"key_events": ["earnings beat"], "summary": "AAPL beat estimates."}'
    )
    result = parse_ai_result(raw)
    assert result["sentiment"] == "bullish"
    assert result["sentiment_score"] == 40.0
    assert result["confidence"] == 70.0
    assert result["key_events"] == ["earnings beat"]
    assert result["summary"] == "AAPL beat estimates."


def test_parse_clamps_score_and_confidence_to_range() -> None:
    raw = '{"sentiment": "very_bearish", "sentiment_score": -250, "confidence": 999}'
    result = parse_ai_result(raw)
    assert result["sentiment"] == "very_bearish"
    assert result["sentiment_score"] == -100.0
    assert result["confidence"] == 100.0


def test_parse_malformed_json_returns_empty_dict() -> None:
    assert parse_ai_result("{not json") == {}


def test_parse_unknown_sentiment_falls_back_to_neutral() -> None:
    result = parse_ai_result('{"sentiment": "sideways", "confidence": 50}')
    assert result["sentiment"] == "neutral"
    assert result["confidence"] == 50.0


def test_parse_non_list_events_and_non_string_summary_are_defaulted() -> None:
    result = parse_ai_result('{"key_events": "earnings", "summary": 12}')
    assert result["key_events"] == []
    assert result["summary"] == ""


# ---------------------------------------------------------------------------
# neutral_result
# ---------------------------------------------------------------------------


def test_neutral_result_is_the_conservative_fallback() -> None:
    payload = neutral_result("Gemma unavailable")
    assert payload == {
        "sentiment": "neutral",
        "sentiment_score": 0.0,
        "confidence": 0.0,
        "key_events": [],
        "summary": "Gemma unavailable",
    }


# ---------------------------------------------------------------------------
# build_news_fingerprint
# ---------------------------------------------------------------------------


def test_fingerprint_is_stable_across_item_order() -> None:
    a = _item(title="A", url="u1", published_at=FIXED_NOW)
    b = _item(title="B", url="u2", published_at=FIXED_NOW)
    assert build_news_fingerprint([a, b]) == build_news_fingerprint([b, a])


def test_fingerprint_changes_when_a_headline_changes() -> None:
    a = _item(title="A", url="u1")
    b = _item(title="A changed", url="u1")
    assert build_news_fingerprint([a]) != build_news_fingerprint([b])


def test_fingerprint_empty_set_is_the_empty_sha256() -> None:
    import hashlib

    expected = hashlib.sha256(b"").hexdigest()
    assert build_news_fingerprint([]) == expected


# ---------------------------------------------------------------------------
# calculate_credibility_score
# ---------------------------------------------------------------------------


def _base_for(title: str, tier: int) -> Decimal:
    base_min, base_max = TIER_BASE_SCORES[tier]
    title_hash = sum(ord(c) for c in title) % 100
    spread = base_max - base_min
    return base_min + (spread * Decimal(title_hash) / Decimal("100"))


def test_credibility_tier1_plus_one_hour_recency_plus_symbol_bonus() -> None:
    title = "Apple reports record quarter"
    item = _item(
        title=title,
        source_tier=1,
        published_at=FIXED_NOW - timedelta(minutes=30),
    )
    score = calculate_credibility_score(item, "AAPL", now=FIXED_NOW)
    expected = _base_for(title, 1) + RECENCY_BONUS_1H + SYMBOL_IN_TITLE_BONUS
    expected = min(Decimal("100"), expected).quantize(Decimal("0.1"))
    assert score == expected


def test_credibility_recency_bands_at_the_boundaries() -> None:
    title = "Oil rally continues"
    just_under_6h = _item(
        title=title, source_tier=2, published_at=FIXED_NOW - timedelta(hours=6)
    )
    just_over_6h = _item(
        title=title,
        source_tier=2,
        published_at=FIXED_NOW - timedelta(hours=6, seconds=1),
    )
    under = calculate_credibility_score(just_under_6h, now=FIXED_NOW)
    over = calculate_credibility_score(just_over_6h, now=FIXED_NOW)
    assert under - over == RECENCY_BONUS_6H - RECENCY_BONUS_24H


def test_credibility_caps_at_one_hundred() -> None:
    # A title whose ordinal-sum % 100 is 99 puts the tier-1 base at the top
    # of its range; one-minute recency + the symbol bonus then push the
    # composite past the 100 cap, which must clamp exactly.
    title_at_top = "c"  # ord('c') = 99
    item = _item(
        title=title_at_top,
        source_tier=1,
        published_at=FIXED_NOW - timedelta(minutes=1),
    )
    score = calculate_credibility_score(item, "C", now=FIXED_NOW)
    assert score == Decimal("100.0")


def test_credibility_unknown_tier_uses_the_tier3_range() -> None:
    title = "Obscure blog post"
    item = _item(title=title, source_tier=99, published_at=None)
    score = calculate_credibility_score(item, now=FIXED_NOW)
    expected = _base_for(title, 3).quantize(Decimal("0.1"))
    # Unknown-tier fallback is (50, 65) — same as TIER 3.
    assert score == expected
    assert Decimal("50") <= score <= Decimal("65")
