"""Data package of the backtester (§6.2).

``loader.py`` knows the network (Alpaca Data API, free IEX feed per
§11.3); ``cache.py`` knows the disk (Parquet partitioned symbol/year,
§7.7). The two layers are deliberately separated so everything that does
not need the API key — the cache, the merge rules, the integrity report —
is testable with synthetic frames alone (P1-1 risk note أ).
"""

from __future__ import annotations
