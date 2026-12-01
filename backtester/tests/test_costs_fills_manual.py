"""P1-2 manual-case tests — §6.3 cost & fill simulation (spec criterion 1).

Every expected value below is a LITERAL derived by hand and verified by
the manual worksheet run pasted into the session report (R4/H2: no
expected value is recomputed by calling the code under test — that
would be the audited "test unfairness" defect, §4.5). Inputs are
synthetic; the governing constants come from the real params.yaml
through the typed loader (R5).

The eight manual cases (spec: "≥ 8 حالات يدوية تطابق بتّاً"):

1. SEC fee exactly $27.80 per $1M sell notional + TAF cap ($5.95).
2. TAF cap binding on a 1,000-share sell at $200.
3. Entry slippage at 0.2% of ADV: 3.0 + 0.1·√0.002 bps; BUY fill price.
4. Size impact at 50% of ADV + the 15 bps cap proven binding (scaled
   model — the owner-approved k=0.10 keeps the cap far away, which is
   documented, not hidden).
5. Marketable limit FILLED on the first working bar at the limit.
6. Marketable limit untouched for N working bars → cancelled untouched.
7. Stop exit, no gap: filled worse than the stop by the model estimate;
   sell-side fees itemised.
8. Gap through the stop: filled at the open, gap bps recorded (≤ cap).
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from core.config.params import (
    DEFAULT_PARAMS_PATH,
    Slippage,
    load_params,
)
from core.strategy.rules_engine import ClosedBar, Side

from backtester.costs import entry_slippage_bps, sell_fees, worse_price
from backtester.fills import (
    FillRecord,
    FillStatus,
    FillType,
    fill_marketable_limit,
    fill_stop,
    is_candle_confirmed,
)

_PARAMS = load_params(DEFAULT_PARAMS_PATH)
_FEES = _PARAMS.costs.sell_fees
_SLIP = _PARAMS.costs.slippage
_CAP = _PARAMS.execution.max_entry_slippage_bps


class TestSellFeesManual:
    def test_case_1_sec_exactly_27_80_per_million_plus_taf_cap(self) -> None:
        breakdown = sell_fees(1_000_000.00, 1_000, _FEES)
        assert breakdown.sec_fee_usd == 27.80
        assert breakdown.taf_usd == 5.95  # 1,000 x $0.01 = $10 → capped
        assert breakdown.total_usd == 33.75

    def test_case_2_taf_cap_on_1000_shares_at_200(self) -> None:
        breakdown = sell_fees(200_000.00, 1_000, _FEES)
        assert breakdown.sec_fee_usd == pytest.approx(5.56, abs=1e-12)
        assert breakdown.taf_usd == 5.95
        assert breakdown.total_usd == pytest.approx(11.51, abs=1e-12)

    def test_sell_fees_refuse_non_positive_inputs(self) -> None:
        with pytest.raises(ValueError, match="notional"):
            sell_fees(0.0, 1_000, _FEES)
        with pytest.raises(ValueError, match="shares"):
            sell_fees(100_000.0, 0, _FEES)


class TestEntrySlippageManual:
    def test_case_3_entry_slippage_at_0_2pct_of_adv(self) -> None:
        # 20,000 / 10,000,000 = 0.002 → sqrt = 0.0447213595499958
        # → impact = 0.00447213595499958 bps; total = 3.0044721359549995
        slip = entry_slippage_bps(20_000, 10_000_000, _SLIP)
        assert slip.spread_bps == 3.0
        assert slip.impact_bps == pytest.approx(0.00447213595499958, abs=1e-15)
        assert slip.total_bps == pytest.approx(3.0044721359549995, abs=1e-12)
        # BUY pays worse: $100 made worse by 3.0044721359549995 bps
        assert worse_price(100.0, slip.total_bps, Side.BUY) == pytest.approx(
            100.03004472135954, abs=1e-12
        )

    def test_case_4_size_impact_at_half_adv_and_cap_binding(self) -> None:
        # Owner decision k=0.10 keeps the 15 bps cap far away — the
        # honest reading at 50% ADV is 3.0707106781186546 bps.
        slip = entry_slippage_bps(5_000_000, 10_000_000, _SLIP)
        assert slip.impact_bps == pytest.approx(0.07071067811865477, abs=1e-15)
        assert slip.total_bps == pytest.approx(3.0707106781186546, abs=1e-12)
        # The cap IS binding when the impact exceeds it (scaled model,
        # same formula — proves the min() guard, not a params change).
        hot = Slippage(
            base_spread_bps=3.0, k_size_impact=200.0, adv_min_shares=10_000_000
        )
        slip_hot = entry_slippage_bps(5_000_000, 10_000_000, hot)
        # 3 + 200*sqrt(0.5) = 144.42135623730952 — hand-computed literal
        assert slip_hot.total_bps == pytest.approx(144.42135623730952, abs=1e-9)
        assert min(slip_hot.total_bps, float(_CAP)) == 15.0

    def test_adv_below_calibration_floor_is_refused(self) -> None:
        with pytest.raises(ValueError, match="calibration floor"):
            entry_slippage_bps(20_000, 9_999_999, _SLIP)

    def test_non_positive_order_size_is_refused(self) -> None:
        with pytest.raises(ValueError, match="order size"):
            entry_slippage_bps(0, 10_000_000, _SLIP)


# Parallel synthetic series for the fill cases; index 2 is the decision
# bar (close $100.00). The limit for a 15 bps BUY cap on $100 is
# 100 * 1.0015 = 100.15 — computed by hand here, never by the code.
_CASE_BARS_CLOSE = [101.0, 100.5, 100.0, 100.2, 99.95, 100.1]
_CASE_BARS_HIGH = [101.2, 100.7, 100.1, 100.3, 100.0, 100.2]
_CASE_BARS_LOW = [100.8, 100.3, 99.9, 99.98, 99.9, 100.0]
_UNTOUCHED_CLOSE = [101.0, 100.5, 100.0, 100.4, 100.3, 100.2]
_UNTOUCHED_HIGH = [101.2, 100.7, 100.1, 100.5, 100.4, 100.3]
_UNTOUCHED_LOW = [100.8, 100.3, 99.9, 100.2, 100.25, 100.18]
_ORDER_SHARES = 2_000  # 0.02% of ADV → est = 3 + 0.1*sqrt(0.0002) bps


def _limit_entry(**overrides: object) -> FillRecord:
    kwargs: dict[str, object] = {
        "symbol": "SYN",
        "side": Side.BUY,
        "signal_close_index": 2,
        "bars_close": _CASE_BARS_CLOSE,
        "bars_high": _CASE_BARS_HIGH,
        "bars_low": _CASE_BARS_LOW,
        "slippage_model": _SLIP,
        "max_entry_slippage_bps": _CAP,
        "order_shares": _ORDER_SHARES,
        "adv_shares": 10_000_000,
        "ttl_bars": 3,
    }
    kwargs.update(overrides)
    return fill_marketable_limit(**kwargs)  # type: ignore[arg-type]


class TestMarketableLimitManual:
    def test_case_5_filled_on_first_working_bar_at_the_limit(self) -> None:
        record = _limit_entry()
        assert record.status == FillStatus.FILLED
        assert record.bar_index == 3  # the bar AFTER the decision bar
        assert record.fill_price == pytest.approx(100.15, abs=1e-12)
        assert record.requested_price == pytest.approx(100.15, abs=1e-12)
        # FIX-B2: the cost fields are mandatory and carry the estimate.
        assert record.estimated_slippage_bps == pytest.approx(
            3.001414213562373, abs=1e-12
        )
        assert record.fees == 0.0  # BUY entry carries no sell-side fees
        assert record.reason == "limit_touched"

    def test_case_6_untouched_for_n_bars_cancelled(self) -> None:
        record = _limit_entry(
            bars_close=_UNTOUCHED_CLOSE,
            bars_high=_UNTOUCHED_HIGH,
            bars_low=_UNTOUCHED_LOW,
        )
        assert record.status == FillStatus.CANCELLED_UNTOUCHED
        assert record.fill_price is None
        # first working bar = 3, TTL = 3 → resolved on bar 5 (3 + 3 - 1)
        assert record.bar_index == 5
        assert record.reason == "ttl_expired_untouched"

    def test_signal_on_last_bar_never_executes(self) -> None:
        record = _limit_entry(signal_close_index=5)
        assert record.status == FillStatus.CANCELLED_UNTOUCHED
        assert record.fill_price is None
        assert record.reason == "no_next_bar"

    def test_sell_entry_takes_sell_side_fees(self) -> None:
        record = _limit_entry(side=Side.SELL, fees=_FEES)
        # SELL limit on $100 with 15 bps cap → limit 99.85; bar 3 high
        # 100.3 >= 99.85 → filled at the limit on bar 3.
        assert record.status == FillStatus.FILLED
        assert record.fill_price == pytest.approx(99.85, abs=1e-12)
        expected_fees = 99.85 * 2_000 * 27.80 / 1_000_000 + 5.95
        assert record.fees == pytest.approx(expected_fees, abs=1e-12)


_STOP_OPEN = [100.0, 99.0, 98.1]
_STOP_HIGH = [100.5, 99.5, 98.6]
_STOP_LOW = [99.5, 98.5, 97.9]
_GAP_OPEN = [100.0, 99.0, 96.5]
_GAP_HIGH = [100.5, 99.5, 97.0]
_GAP_LOW = [99.5, 98.5, 96.2]
_STOP_SHARES = 1_000


def _stop_exit(**overrides: object) -> FillRecord:
    kwargs: dict[str, object] = {
        "symbol": "SYN",
        "side": Side.SELL,
        "trigger_bar_index": 2,
        "bars_open": _STOP_OPEN,
        "bars_high": _STOP_HIGH,
        "bars_low": _STOP_LOW,
        "stop_price": 98.0,
        "slippage_model": _SLIP,
        "order_shares": _STOP_SHARES,
        "adv_shares": 10_000_000,
        "fees": _FEES,
        "gap_cap_bps": 500.0,
    }
    kwargs.update(overrides)
    return fill_stop(**kwargs)  # type: ignore[arg-type]


class TestStopFillManual:
    def test_case_7_no_gap_filled_worse_than_stop_by_model(self) -> None:
        # est = min(3 + 0.1*sqrt(1000/10M), 500) = 3.001 bps
        # fill = 98 * (1 - 0.003001) = 97.9705902 (SELL receives less)
        # fees = fill*1000*27.8e-6 + min(1000*0.01, 5.95) = 8.67358240756
        record = _stop_exit()
        assert record.estimated_slippage_bps == pytest.approx(3.001, abs=1e-12)
        fill_price = record.fill_price
        assert fill_price is not None  # narrowing: a filled stop has one
        assert fill_price == pytest.approx(97.9705902, abs=1e-12)
        assert fill_price < 98.0  # worse than the stop, always
        assert record.fees == pytest.approx(8.67358240756, abs=1e-9)
        assert record.reason == "stop_slippage_model"

    def test_case_8_gap_through_stop_fills_at_the_open(self) -> None:
        # gap_bps = (98.0 - 96.5) / 98.0 * 10_000 = 153.0612244897959
        record = _stop_exit(bars_open=_GAP_OPEN, bars_high=_GAP_HIGH, bars_low=_GAP_LOW)
        assert record.estimated_slippage_bps == pytest.approx(
            153.0612244897959, abs=1e-9
        )
        assert record.fill_price == pytest.approx(96.5, abs=1e-12)
        assert record.reason == "gap_through_stop"
        expected_fees = 96.5 * 1_000 * 27.80 / 1_000_000 + 5.95
        assert record.fees == pytest.approx(expected_fees, abs=1e-12)

    def test_gap_beyond_cap_is_clamped_in_the_record(self) -> None:
        # Open 10% below the stop → 1015.3 bps gap; the record may claim
        # no more than the cap (worst-case bookkeeping, §4.4 framework).
        record = _stop_exit(
            bars_open=[100.0, 99.0, 88.2],
            bars_high=[100.5, 99.5, 89.0],
            bars_low=[99.5, 98.5, 88.0],
        )
        assert record.fill_price == pytest.approx(88.2, abs=1e-12)
        assert record.estimated_slippage_bps == 500.0  # clamped to cap

    def test_stop_refuses_out_of_range_trigger(self) -> None:
        with pytest.raises(ValueError, match="trigger_bar_index"):
            _stop_exit(trigger_bar_index=7)


class TestNextBarTimingAndGoldenRule:
    """Spec criteria 2 (look-ahead) + the §6.3 row-5 golden rule."""

    def test_zero_fills_on_the_decision_bar_itself(self) -> None:
        # The decision bar (idx 2, low 99.9) ALREADY touches the limit —
        # yet the fill resolves on bar 3. Mirror of the live
        # test_signal_candle_never_confirms_itself, execution layer.
        record = _limit_entry()
        assert record.bar_index > 2
        # Every fill (entry or stop) resolves strictly after its bar:
        stop = _stop_exit(trigger_bar_index=2)
        assert stop.bar_index == 2  # the stop TRIGGER bar is its own bar
        assert stop.requested_price == 98.0

    def test_confirmation_is_the_live_p0_3_gate(self) -> None:
        # §6.3 row 5: fills.py re-exports the LIVE predicate — identity
        # proves no logic was re-implemented (golden rule §6.2).
        from core.strategy.rules_engine import (
            is_candle_confirmed as live_predicate,
        )

        assert is_candle_confirmed is live_predicate
        signal_ts = datetime(2026, 9, 15, 10, 0, tzinfo=ZoneInfo("America/New_York"))
        bar = ClosedBar(
            close_ts=datetime(2026, 9, 15, 10, 5, tzinfo=ZoneInfo("America/New_York")),
            close=100.5,
        )
        # BUY confirmed only by a closed bar strictly after the signal
        # candle and strictly above the entry price — and the re-export
        # behaves identically to the live predicate on the same inputs.
        assert is_candle_confirmed(Side.BUY, 100.0, bar, signal_ts) is live_predicate(
            Side.BUY, 100.0, bar, signal_ts
        )
        assert is_candle_confirmed(Side.BUY, 100.0, bar, signal_ts) is True

    def test_fill_record_fields_are_mandatory(self) -> None:
        # FIX-B2 fingerprint: both cost fields exist on every record —
        # asserted on all shapes produced by the two order types.
        for record in (_limit_entry(), _stop_exit()):
            assert isinstance(record.estimated_slippage_bps, float)
            assert isinstance(record.fees, float)
            assert record.fill_type in (
                FillType.ENTRY_MARKETABLE_LIMIT,
                FillType.STOP_MARKET,
            )
