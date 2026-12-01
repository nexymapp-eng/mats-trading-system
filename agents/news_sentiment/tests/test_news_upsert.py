"""Session 11 (NS5) tests for _news_upsert idempotency and race handling."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from agents.news_sentiment.main import _news_upsert


def _row(url: str = "https://example.com/news/story?utm=x") -> dict:
    return {
        "url": url,
        "title": "Some Headline",
        "source": "example",
        "published_at": "2026-08-28T00:00:00+00:00",
    }


@patch("agents.news_sentiment.main.log")
def test_existing_dedupe_key_is_not_reinserted(_log):
    """A row with the same dedupe_key must not be inserted again (NS5)."""
    client = MagicMock()
    client.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value = MagicMock(
        data=[{"id": "existing-1"}]
    )

    result = _news_upsert(client, _row())

    assert result.data == [{"id": "existing-1"}]
    inserted = [c for c in client.table.return_value.method_calls if c[0] == "insert"]
    assert inserted == [], "duplicate news must never be inserted"
    client.table.return_value.insert.assert_not_called()


@patch("agents.news_sentiment.main.log")
def test_unique_violation_race_is_treated_as_duplicate(_log):
    """NS5: losing a unique-index race is a duplicate, not a failure."""
    client = MagicMock()
    client.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value = MagicMock(
        data=[]
    )
    client.table.return_value.insert.return_value.execute.side_effect = RuntimeError(
        '{"code":"23505","message":"duplicate key value violates unique constraint '
        'idx_news_items_dedupe_key_unique"}'
    )

    result = _news_upsert(client, _row())

    assert result is None
    _log.assert_called_once()


@patch("agents.news_sentiment.main.log")
def test_other_insert_errors_propagate(_log):
    """Failures other than a dedupe race must never be swallowed."""
    client = MagicMock()
    client.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value = MagicMock(
        data=[]
    )
    client.table.return_value.insert.return_value.execute.side_effect = RuntimeError(
        "connection refused"
    )

    with pytest.raises(RuntimeError, match="connection refused"):
        _news_upsert(client, _row())

    _log.assert_not_called()
