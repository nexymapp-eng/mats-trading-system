"""Backtesting package (§6.2) — event-driven replay of historical bars.

The Golden Rule (§6.2): the engine imports ``strategy/`` and ``risk/``
**themselves** from ``core/`` (trading-core) — the logic is never
re-implemented. Any divergence between the backtester and the live
execution path is a bug to fix immediately.

Package layout (literal §6.2):

- ``engine.py`` — bar-by-bar event-driven replay loop (live in P1-3).
- ``data/loader.py`` — fetch historical bars from the Alpaca Data API
  (free IEX feed, §11.3) and hand them to the cache layer.
- ``data/cache.py`` — local Parquet store partitioned (symbol/year):
  data is bought once and reused by every experiment (§7.7).
- ``costs.py`` — SEC/TAF fees + half-spread + size-impact slippage (P1-2).
- ``fills.py`` — realistic fill simulation per §6.3 (P1-2).
- ``metrics.py`` — Sharpe, Sortino, PF, MaxDD, CAGR, hit-rate, expectancy (P1-4).
- ``walkforward.py`` — In-Sample/Out-of-Sample split + moving windows (P1-4).
- ``report.py`` — per-experiment report and cross-experiment bundle (P1-4).

Timeline rule (§6.4): signals fill on the bar AFTER the decision bar —
no look-ahead anywhere in the package.
"""
