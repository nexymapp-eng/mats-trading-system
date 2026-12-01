"""Trading-calendar tests (P0-11, FIX-B7 acceptance).

The governing test is the literal FIX-B7 criterion on the XNYS calendar:
Thanksgiving 2026-11-26 is a closed session and the day after,
2026-11-27, is a 13:00 ET half day — both classified by the exchange
calendar, with no manual holiday math anywhere. The DST pair proves a
summer and a winter session keep the same 09:30 ET wall-clock open while
their UTC stamps differ by the offset (the timezone shift cannot break
the session). Weekend and helper-classification edges round this out.
"""

from __future__ import annotations

from datetime import date

from core.config.params import get_params
from core.data.calendar import (
    is_half_day,
    is_session_day,
    next_session,
    session_close,
    session_open,
)

ET_KEY = get_params().market.timezone


class TestGoverningFixB7Holidays:
    def test_thanksgiving_2026_11_26_is_closed(self) -> None:
        assert is_session_day(date(2026, 11, 26)) is False
        assert session_open(date(2026, 11, 26)) is None
        assert session_close(date(2026, 11, 26)) is None
        assert is_half_day(date(2026, 11, 26)) is False

    def test_day_after_thanksgiving_2026_11_27_is_half_day(self) -> None:
        assert is_session_day(date(2026, 11, 27)) is True
        assert is_half_day(date(2026, 11, 27)) is True
        close = session_close(date(2026, 11, 27))
        assert close is not None
        assert close.strftime("%H:%M") == "13:00"
        assert close.strftime("%H:%M") < get_params().market.session.close

    def test_regular_session_day_2026_11_25_is_full_length(self) -> None:
        assert is_session_day(date(2026, 11, 25)) is True
        assert is_half_day(date(2026, 11, 25)) is False
        session_opens = session_open(date(2026, 11, 25))
        session_closes = session_close(date(2026, 11, 25))
        assert session_opens is not None and session_closes is not None
        assert session_opens.strftime("%H:%M") == get_params().market.session.open
        assert session_closes.strftime("%H:%M") == get_params().market.session.close


class TestDstSummerWinter:
    def test_summer_session_keeps_0930_et_wall_time(self) -> None:
        session_opens = session_open(date(2026, 7, 15))
        assert session_opens is not None
        assert ET_KEY in str(session_opens.tz)
        assert session_opens.strftime("%H:%M") == "09:30"
        assert session_opens.tz_convert("UTC").strftime("%H:%M") == "13:30"

    def test_winter_session_keeps_0930_et_wall_time(self) -> None:
        session_opens = session_open(date(2026, 12, 15))
        assert session_opens is not None
        assert ET_KEY in str(session_opens.tz)
        assert session_opens.strftime("%H:%M") == "09:30"
        assert session_opens.tz_convert("UTC").strftime("%H:%M") == "14:30"


class TestWeekendsAndNextSession:
    def test_weekend_is_not_a_session_day(self) -> None:
        assert is_session_day(date(2026, 11, 28)) is False

    def test_next_session_skips_thanksgiving_to_half_day(self) -> None:
        assert next_session(date(2026, 11, 26)) == date(2026, 11, 27)

    def test_next_session_skips_weekend_to_monday(self) -> None:
        assert next_session(date(2026, 11, 27)) == date(2026, 11, 30)
