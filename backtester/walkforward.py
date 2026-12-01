"""Walk-forward splitting (§6.4, live in P1-4).

Structure committed now per §6.2; session P1-4 must implement the fixed
pre-declared time split (In-Sample 2022-01 → 2025-06; Out-of-Sample
2025-07 → 2026-08, untouched until final approval) plus moving 12-month
training windows scored on the rolling test month, aggregating OOS cuts
only.
"""
