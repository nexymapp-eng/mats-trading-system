"""MATS trading-core (v2) — single-core architecture per Master Plan §3.1.

Sub-package map (populated session by session from P0-2 onward):

- ``strategy``: pure signal logic — zero I/O (C1)
- ``risk``: the only module allowed to make risk decisions (FIX-A2)
- ``compliance``: shariah gate — unclassified means blocked (R8)
- ``advisor``: Gemma reporting/alerting layer — never called from the pipeline (R7)
- ``pipeline``: the decision pipeline orchestration
- ``execution``: the only module that may touch the broker (C7)
- ``scheduler``: the single APScheduler instance (C4)
- ``monitors``: fills, trailing, EOD, circuit breaker, heat
- ``data``: historical/live data access for the backtester and the core
- ``config``: typed params.yaml loader (the single source of truth, R5)
"""
