"""Real trading calendar over ``pandas_market_calendars`` (P0-11, FIX-B7).

Every session-day question — is today a trading day, when does it open and
close, is it an early-close day, what is the next session — is answered by
the XNYS exchange calendar named in ``params.yaml`` (``market.calendar``),
converted to the exchange-local timezone from params (``market.timezone``).
No weekday math and no hardcoded holiday tables: Thanksgiving, early closes,
and DST shifts are whatever the exchange calendar says they are (the
governing acceptance is the literal FIX-B7 test: 2026-11-26 closed and
2026-11-27 a 13:00 ET half day, plus a summer/winter pair keeping the same
09:30 ET wall-clock open).

All functions take the date explicitly (C6 — no hidden clock) and classify
unavailability honestly: a non-session day has no open/close (``None``) and
is not a half day (``False``); ``next_session`` returns ``None`` when no
session exists within one year ahead — never an invented date. The regular
close used for half-day detection is the one configured in params
(``market.session.close``), so the definition stays single-sourced.
"""

from __future__ import annotations

from datetime import date, time, timedelta
from functools import lru_cache
from typing import TYPE_CHECKING, cast

import pandas_market_calendars as mcal

from core.config.params import get_params

if TYPE_CHECKING:
    import pandas as pd

__all__ = [
    "is_half_day",
    "is_session_day",
    "next_session",
    "session_close",
    "session_open",
]

_SESSION_CACHE_SIZE = 64
_NEXT_SESSION_WINDOW_DAYS = 366


@lru_cache(maxsize=4)
def _exchange_calendar() -> mcal.MarketCalendar:
    """The exchange calendar named by params — the only holiday authority."""
    return mcal.get_calendar(get_params().market.calendar)


@lru_cache(maxsize=_SESSION_CACHE_SIZE)
def _session_stamps(day: date) -> tuple[pd.Timestamp | None, pd.Timestamp | None]:
    """(open, close) in exchange-local time for ``day``; (None, None) when closed."""
    frame = _exchange_calendar().schedule(
        start_date=day.isoformat(), end_date=day.isoformat()
    )
    if frame.empty:
        return None, None
    tz = get_params().market.timezone
    market_open = frame.iloc[0]["market_open"].tz_convert(tz)
    market_close = frame.iloc[0]["market_close"].tz_convert(tz)
    return market_open, market_close


def _regular_close_time() -> time:
    """The regular session close configured in params (``market.session.close``)."""
    return time.fromisoformat(get_params().market.session.close)


def is_session_day(day: date) -> bool:
    """True when ``day`` is an exchange trading session per the calendar."""
    return _session_stamps(day)[0] is not None


def session_open(day: date) -> pd.Timestamp | None:
    """Exchange-local open timestamp of ``day``, or ``None`` when closed."""
    return _session_stamps(day)[0]


def session_close(day: date) -> pd.Timestamp | None:
    """Exchange-local close timestamp of ``day``, or ``None`` when closed."""
    return _session_stamps(day)[1]


def is_half_day(day: date) -> bool:
    """True when ``day`` is a session whose scheduled close is strictly
    earlier than the regular close configured in params (``market.session.close``).

    A non-session day classifies ``False`` — it is not a shortened session,
    it is no session at all.
    """
    _, close = _session_stamps(day)
    if close is None:
        return False
    return close.time() < _regular_close_time()


def next_session(day: date) -> date | None:
    """First session strictly after ``day`` (weekends and holidays skipped).

    Returns ``None`` when the calendar lists no session within one year
    ahead — classified unavailability, never an invented date.
    """
    start = day + timedelta(days=1)
    frame = _exchange_calendar().schedule(
        start_date=start.isoformat(),
        end_date=(day + timedelta(days=_NEXT_SESSION_WINDOW_DAYS)).isoformat(),
    )
    if frame.empty:
        return None
    return cast("pd.Timestamp", frame.index[0]).date()
