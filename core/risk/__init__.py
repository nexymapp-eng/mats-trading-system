"""Risk decisions: limits, heat, cooldown, sizing — from params.yaml only (R5, FIX-A2).

P0-4/P0-5 fill the pure kernel:

- ``limits``   — concurrency gate, shrink-only notional cap (FIX-A4),
  halt ladder (daily/weekly/kill), three-losing-days pause;
- ``heat``     — risk-at-stop exposure math + graduated classification
  with the gross-exposure backstop;
- ``cooldown`` — post-trade symbol cooldown window, expiry evaluation and
  the most-restrictive-record pick;
- ``sizing``   — the §4.4 risk-budget position-size derivation (FIX-C2):
  worst-case re-anchored quantity, shrink-only notional ceiling, Alpaca-grid
  floor rounding and STOP_EXECUTION_ANOMALY detection.

Every threshold is a mandatory argument built from ``params.yaml`` via the
modules' ``from_params`` constructors; the legacy ``shared/risk_constants``
values are never read in the new path. The package is zero-I/O (C1):
identical inputs always yield identical outputs.
"""
