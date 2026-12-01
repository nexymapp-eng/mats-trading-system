"""Unit tests covering Session 13 defect fixes.

Covers:
- P3-5: resilient pandas-ta column resolution in indicators.py
- P3-6: support/resistance quality guards on short data (patterns.py)
- P3-7: generic crypto news filter restricted to major crypto symbols
- N20: thread-safe Supabase client singleton
- N21: quote-suffix-only stripping + SAHMK fallback staleness flag
- SM10: daily_report breakeven classification and close_reason buckets
"""

from __future__ import annotations

import sys
import threading
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pandas as pd
import pytest
from agents.news_sentiment.collectors import rss_feeds
from agents.technical_analysis.indicators import _find_column, calculate_indicators
from agents.technical_analysis.patterns import (
    SR_MIN_DATA_POINTS,
    find_support_resistance,
)
from scripts.daily_report import (
    classify_trade_pnl,
    count_close_reason_buckets,
    split_outcomes,
)

from shared.price_fetcher import (
    PriceResult,
    _fetch_gulf_stock_price,
    _strip_quote_suffix,
)


def _make_ohlcv(n: int = 250, seed: int = 42) -> pd.DataFrame:
    """Deterministic OHLCV frame for indicator tests."""
    rng = np.random.default_rng(seed)
    close = 100 + np.cumsum(rng.normal(0, 1, n))
    high = close + np.abs(rng.normal(0, 0.5, n))
    low = close - np.abs(rng.normal(0, 0.5, n))
    open_ = close + rng.normal(0, 0.3, n)
    volume = np.abs(rng.normal(1_000_000, 100_000, n))
    return pd.DataFrame(
        {"open": open_, "high": high, "low": low, "close": close, "volume": volume}
    )


class TestP35IndicatorColumnResolution:
    """P3-5: pandas-ta column detection must not depend on one literal name."""

    def test_find_column_exact_match_wins(self) -> None:
        columns = ["ATRr_14", "ATRr_7"]
        assert _find_column(columns, "ATRr_14", "ATRr_") == "ATRr_14"

    def test_find_column_prefix_fallback(self) -> None:
        # Simulates a pandas-ta version emitting a different suffix.
        columns = ["ATR_14"]
        assert _find_column(columns, "ATRr_14", "ATRr_", "ATR_") == "ATR_14"

    def test_find_column_missing_returns_none(self) -> None:
        assert _find_column(["close", "volume"], "RSI_14", "RSI_") is None

    def test_calculate_indicators_resolves_all_columns(self) -> None:
        df = _make_ohlcv()
        result = calculate_indicators(df)
        # Every prefix-resolved series must produce a non-zero value â€”
        # a zero would mean a silently missing column.
        assert result.rsi != Decimal("0")
        assert result.atr != Decimal("0")
        assert result.adx != Decimal("0")
        assert result.macd_value != Decimal("0")
        assert result.stochastic_rsi != Decimal("0")
        assert result.volume_ma != Decimal("0")

    def test_calculate_indicators_survives_column_renaming(self) -> None:
        # P3-5 core scenario: a pandas-ta naming change (ATRr_14 -> ATR_14)
        # must degrade to the fallback column, not to silent zeros.
        df = _make_ohlcv()
        result = calculate_indicators(df)
        df_renamed = df.rename(columns={"ATRr_14": "ATR_14"})
        result_renamed = calculate_indicators(df_renamed)
        assert result_renamed.atr == result.atr


class TestP36SupportResistanceGuards:
    """P3-6: short frames must not produce noisy support/resistance levels."""

    def test_short_frame_returns_empty_levels(self) -> None:
        df = _make_ohlcv(SR_MIN_DATA_POINTS - 1)
        support, resistance = find_support_resistance(df)
        assert support == []
        assert resistance == []

    def test_valid_frame_returns_levels(self) -> None:
        df = _make_ohlcv()
        support, resistance = find_support_resistance(df)
        assert len(support) > 0
        assert len(resistance) > 0
        # Levels must lie within the observed price range.
        assert max(support) <= df["low"].max()
        assert min(resistance) >= df["high"].min()

    def test_all_noise_frame_returns_empty_levels(self) -> None:
        # Monotonic series has no local extrema â€” must yield empty lists
        # rather than fabricating levels.
        n = SR_MIN_DATA_POINTS + 10
        df = pd.DataFrame(
            {
                "open": np.arange(float(n)),
                "high": np.arange(float(n)) + 1.0,
                "low": np.arange(float(n)) - 1.0,
                "close": np.arange(float(n)),
                "volume": np.ones(n),
            }
        )
        support, resistance = find_support_resistance(df)
        assert support == []
        assert resistance == []


class TestP37GenericCryptoFilter:
    """P3-7: generic crypto news passes only for major crypto symbols."""

    @staticmethod
    def _entry(title: str, summary: str = "") -> MagicMock:
        entry = MagicMock()
        entry.title = title
        entry.link = "https://example.com/article"
        entry.summary = summary
        return entry

    @staticmethod
    def _patch_feedparser(entries: list[MagicMock]) -> MagicMock:
        mock_feedparser = MagicMock()
        mock_feed = MagicMock()
        mock_feed.bozo = False
        mock_feed.entries = entries
        mock_feedparser.parse.return_value = mock_feed
        return mock_feedparser

    def test_generic_crypto_news_excluded_for_stock_symbol(self) -> None:
        entries = [self._entry("Bitcoin leads crypto market rally")]
        with patch.object(rss_feeds, "feedparser", self._patch_feedparser(entries)):
            items = rss_feeds.collect_rss_news("AAPL")
        assert items == []

    def test_generic_crypto_news_included_for_major_crypto(self) -> None:
        entries = [self._entry("Bitcoin leads crypto market rally")]
        with patch.object(rss_feeds, "feedparser", self._patch_feedparser(entries)):
            items = rss_feeds.collect_rss_news("BTCUSDT")
        # The mock feed is returned once per configured feed.
        assert len(items) == len(rss_feeds.DEFAULT_RSS_FEEDS)

    def test_symbol_mention_included_regardless_of_asset_type(self) -> None:
        entries = [self._entry("AAPL announces record quarterly revenue")]
        with patch.object(rss_feeds, "feedparser", self._patch_feedparser(entries)):
            items = rss_feeds.collect_rss_news("AAPL")
        assert len(items) == len(rss_feeds.DEFAULT_RSS_FEEDS)

    def test_minor_crypto_not_matched_by_generic_filter(self) -> None:
        # A non-listed base symbol must not unlock the generic filter even
        # though "crypto" appears in the text.
        entries = [self._entry("General crypto market update")]
        with patch.object(rss_feeds, "feedparser", self._patch_feedparser(entries)):
            items = rss_feeds.collect_rss_news("SOMETHINGELSEUSDT")
        assert items == []


class TestN20ThreadSafeSupabaseSingleton:
    """N20: singleton creation must be guarded by a lock."""

    def test_get_supabase_client_returns_same_instance(self) -> None:
        import shared.supabase_client as sc

        with patch.object(sc, "create_client", return_value=MagicMock()) as mock_create:
            sc._client = None
            try:
                first = sc.get_supabase_client()
                second = sc.get_supabase_client()
                assert first is second
                assert mock_create.call_count == 1
            finally:
                sc._client = None

    def test_concurrent_first_calls_create_single_client(self) -> None:
        import shared.supabase_client as sc

        with patch.object(sc, "create_client", return_value=MagicMock()) as mock_create:
            sc._client = None
            try:
                results: list[object] = []
                barrier = threading.Barrier(8)

                def worker() -> None:
                    barrier.wait()
                    results.append(sc.get_supabase_client())

                threads = [threading.Thread(target=worker) for _ in range(8)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()

                assert len(results) == 8
                assert all(r is results[0] for r in results)
                assert mock_create.call_count == 1
            finally:
                sc._client = None


class TestN21PriceFetcherQuoteSuffix:
    """N21: quote-currency stripping + SAHMK fallback staleness."""

    def test_strip_quote_suffix_trailing_only(self) -> None:
        assert _strip_quote_suffix("BTCUSDT") == "BTC"
        assert _strip_quote_suffix("BTCUSD") == "BTC"
        assert _strip_quote_suffix("AAPL") == "AAPL"

    def test_strip_quote_suffix_never_removes_midstring_usd(self) -> None:
        # The old .replace("USD", "") destroyed any symbol containing USD.
        assert _strip_quote_suffix("USDOLLAR") == "USDOLLAR"
        assert _strip_quote_suffix("USD") == "USD"  # bare quote currency untouched

    @pytest.mark.asyncio
    async def test_sahmk_fallback_marked_stale(self) -> None:
        """SAHMK fallback data must carry is_stale=True (N21)."""
        fake_marketaux = MagicMock()
        fake_marketaux.get_gulf_quote = AsyncMock(side_effect=RuntimeError("down"))
        fake_sahmk = MagicMock()
        fake_sahmk.get_quote_fallback = AsyncMock(return_value={"price": 25.5})

        with (
            patch.dict(
                sys.modules,
                {
                    "agents.technical_analysis.data_sources.marketaux_fetcher": fake_marketaux,
                    "agents.technical_analysis.data_sources.sahmk_fetcher": fake_sahmk,
                },
            ),
            patch("shared.price_fetcher.is_market_open", return_value=True),
        ):
            result = _fetch_gulf_stock_price("2222.SR", datetime.now(tz=UTC))

        assert isinstance(result, PriceResult)
        assert result.source == "sahmk_fallback"
        assert result.is_stale is True
        assert result.price == Decimal("25.5")


class TestSM10DailyReportStats:
    """SM10: breakeven and close_reason buckets must match reality."""

    def test_breakeven_is_not_a_loser(self) -> None:
        assert classify_trade_pnl(10.0) == "WIN"
        assert classify_trade_pnl(-5.0) == "LOSS"
        assert classify_trade_pnl(0.0) == "BE"
        assert classify_trade_pnl(0.0000001) == "WIN"

    def test_split_outcomes_separates_breakeven(self) -> None:
        trades = [
            {"pnl": 100},
            {"pnl": -50},
            {"pnl": 0},
            {"pnl": None},  # _to_float(None) -> 0.0 -> breakeven
        ]
        winners, losers, breakeven = split_outcomes(trades)
        assert len(winners) == 1
        assert len(losers) == 1
        assert len(breakeven) == 2

    def test_close_reason_buckets_match_written_values(self) -> None:
        trades = [
            {"close_reason": "stop_loss"},
            {"close_reason": "trailing"},
            {"close_reason": "full_tp"},
            {"close_reason": "tp3_full_exit"},
            {"close_reason": "smart_exit"},
            {"close_reason": "broker_submit_failed"},
            {"close_reason": "manual_close"},
            {"close_reason": None},
        ]
        buckets = count_close_reason_buckets(trades)
        assert buckets["stop_loss"] == 2
        assert buckets["take_profit"] == 2
        assert buckets["smart_exit"] == 1
        assert buckets["other"] == 3  # broker_submit_failed + manual + None

    def test_legacy_take_profit_value_is_not_a_bucket(self) -> None:
        # "take_profit" is never written by the system (SM10) â€” it must not
        # silently match the TP bucket; it surfaces under "other".
        buckets = count_close_reason_buckets([{"close_reason": "take_profit"}])
        assert buckets["take_profit"] == 0
        assert buckets["other"] == 1
