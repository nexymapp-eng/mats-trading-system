"""Data sources for Technical Analysis agent.

Provides fetchers for different asset types:
- marketaux_fetcher: PRIMARY for Gulf stocks (news + sentiment + OHLCV)
- sahmk_fetcher: FALLBACK for Gulf stocks (price data only)
"""

from __future__ import annotations
