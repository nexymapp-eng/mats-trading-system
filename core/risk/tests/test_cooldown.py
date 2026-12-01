"""Unit tests for core/risk/cooldown.py (P0-4 acceptance criteria).

Hand-computed worksheet (report §5): a trade closed 2026-09-11 10:00 UTC
with the params window of 4 hours expires at 14:00 UTC — blocked at 12:00,
re-opened at exactly 14:00 (legacy strict ``>`` comparison, :70). All
instants are timezone-aware and fixed: this package never reads the clock.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from core.risk import cooldown as cd

# params.yaml (risk.cooldown_after_trade_close_hours) — the governing value.
PARAMS_CONFIG = cd.CooldownConfig(hours_after_trade_close=4.0)

CLOSED_AT = datetime(2026, 9, 11, 10, 0, tzinfo=UTC)  # trade close instant
EXPIRY = datetime(2026, 9, 11, 14, 0, tzinfo=UTC)  # 10:00 + 4h (worksheet)


def _record(until: datetime, symbol: str = "AAPL") -> cd.CooldownRecord:
    return cd.CooldownRecord(symbol=symbol, trade_id="trade-1", cooldown_until=until)


class TestCooldownConfig:
    def test_params_window_constructs(self) -> None:
        assert PARAMS_CONFIG.hours_after_trade_close == 4.0

    def test_negative_window_rejected(self) -> None:
        with pytest.raises(ValueError, match="hours_after_trade_close"):
            cd.CooldownConfig(hours_after_trade_close=-1.0)

    def test_zero_window_is_legal(self) -> None:
        assert cd.CooldownConfig(hours_after_trade_close=0.0)


class TestCooldownRecord:
    def test_valid_record_constructs(self) -> None:
        record = _record(EXPIRY)
        assert record.symbol == "AAPL"
        assert record.cooldown_until == EXPIRY

    def test_naive_expiry_rejected(self) -> None:
        naive = datetime(2026, 9, 11, 14, 0)  # no tzinfo
        with pytest.raises(ValueError, match="timezone-aware"):
            _record(naive)

    @pytest.mark.parametrize(
        ("field_name", "value"), [("symbol", "  "), ("trade_id", "")]
    )
    def test_empty_identifiers_rejected(self, field_name: str, value: str) -> None:
        kwargs: dict[str, object] = {
            "symbol": "AAPL",
            "trade_id": "trade-1",
            "cooldown_until": EXPIRY,
        }
        kwargs[field_name] = value
        with pytest.raises(ValueError, match=field_name):
            cd.CooldownRecord(**kwargs)  # type: ignore[arg-type]


class TestCooldownExpiry:
    def test_hand_computed_four_hour_window(self) -> None:
        # Worksheet: closed 10:00 UTC + 4h window → 14:00 UTC.
        assert cd.cooldown_expiry(CLOSED_AT, PARAMS_CONFIG) == EXPIRY

    def test_zero_window_returns_close_instant(self) -> None:
        zero = cd.CooldownConfig(hours_after_trade_close=0.0)
        assert cd.cooldown_expiry(CLOSED_AT, zero) == CLOSED_AT

    def test_naive_closed_at_rejected(self) -> None:
        with pytest.raises(ValueError, match="timezone-aware"):
            cd.cooldown_expiry(datetime(2026, 9, 11, 10, 0), PARAMS_CONFIG)


class TestMostRestrictiveRecord:
    def test_latest_expiry_wins(self) -> None:
        records = [
            _record(datetime(2026, 9, 11, 12, 0, tzinfo=UTC)),
            _record(datetime(2026, 9, 11, 16, 0, tzinfo=UTC)),
            _record(datetime(2026, 9, 11, 10, 0, tzinfo=UTC)),
        ]
        assert cd.most_restrictive_record(records) == records[1]

    def test_empty_returns_none(self) -> None:
        assert cd.most_restrictive_record([]) is None

    def test_single_record_returned(self) -> None:
        assert cd.most_restrictive_record([_record(EXPIRY)]) == _record(EXPIRY)

    def test_mixed_symbols_rejected(self) -> None:
        with pytest.raises(ValueError, match="single symbol"):
            cd.most_restrictive_record(
                [_record(EXPIRY, "AAPL"), _record(EXPIRY, "MSFT")]
            )


class TestIsSymbolBlocked:
    """Legacy comparison verbatim: blocked while ``cooldown_until > now``."""

    def test_blocked_before_expiry(self) -> None:
        now = datetime(2026, 9, 11, 12, 0, tzinfo=UTC)
        decision = cd.is_symbol_blocked(_record(EXPIRY), "AAPL", now)
        assert decision.is_blocked is True
        assert decision.reason == "cooldown_active"
        assert decision.unblocks_at == EXPIRY

    def test_expiry_boundary_reopens_exactly(self) -> None:
        # now == cooldown_until → NOT blocked (strict >, legacy :70).
        decision = cd.is_symbol_blocked(_record(EXPIRY), "AAPL", EXPIRY)
        assert decision.is_blocked is False
        assert decision.reason == "not_blocked"
        assert decision.unblocks_at == EXPIRY  # audit trail keeps the expiry

    def test_after_expiry_not_blocked(self) -> None:
        now = datetime(2026, 9, 11, 14, 0, 1, tzinfo=UTC)
        assert cd.is_symbol_blocked(_record(EXPIRY), "AAPL", now).is_blocked is False

    def test_no_record_is_positive_no_cooldown_signal(self) -> None:
        decision = cd.is_symbol_blocked(None, "AAPL", EXPIRY)
        assert decision.is_blocked is False
        assert decision.reason == "not_blocked"
        assert decision.unblocks_at is None

    def test_symbol_comparison_case_insensitive(self) -> None:
        now = datetime(2026, 9, 11, 12, 0, tzinfo=UTC)
        assert (
            cd.is_symbol_blocked(_record(EXPIRY, "aapl"), "AAPL", now).is_blocked
            is True
        )

    def test_symbol_mismatch_fails_closed(self) -> None:
        # A record for another symbol must never silently decide AAPL.
        with pytest.raises(ValueError, match="does not match"):
            cd.is_symbol_blocked(_record(EXPIRY, "MSFT"), "AAPL", EXPIRY)

    def test_naive_now_rejected(self) -> None:
        with pytest.raises(ValueError, match="timezone-aware"):
            cd.is_symbol_blocked(_record(EXPIRY), "AAPL", datetime(2026, 9, 11, 12, 0))

    def test_empty_symbol_rejected(self) -> None:
        with pytest.raises(ValueError, match="symbol"):
            cd.is_symbol_blocked(_record(EXPIRY), "  ", EXPIRY)

    def test_deterministic_replay(self) -> None:
        """C6 replay with teeth (P0-16-F1).

        The previous version compared two identical calls and nothing else —
        a constant (wrong) decision satisfied it. This version pins the
        decision CONTENT, compares two DISTINCT but equal inputs, and adds
        the contrast case one second past expiry: a decision that ignores
        the injected clock cannot pass both halves.
        """
        now = datetime(2026, 9, 11, 12, 0, tzinfo=UTC)
        first = cd.is_symbol_blocked(_record(EXPIRY), "AAPL", now)
        second = cd.is_symbol_blocked(_record(EXPIRY), "AAPL", now)  # fresh objects

        # Content pin: a blocked decision carries the legacy vocabulary and
        # the exact instant the block lifts.
        assert first.is_blocked is True
        assert first.reason == "cooldown_active"
        assert first.unblocks_at == EXPIRY
        assert first == second  # equal inputs → identical decision

        # Contrast (the clock must matter): one second past expiry the same
        # record no longer blocks — and the expiry instant is still reported.
        reopened = cd.is_symbol_blocked(
            _record(EXPIRY), "AAPL", EXPIRY + timedelta(seconds=1)
        )
        assert reopened.is_blocked is False
        assert reopened.reason == "not_blocked"
        assert reopened != first
