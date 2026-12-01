"""Shared portfolio lookup helpers."""

from __future__ import annotations

from typing import Any


def active_portfolio_query(client: Any, columns: str = "*") -> Any:
    """Return a Supabase query constrained to the single active portfolio."""
    return client.table("portfolio").select(columns).eq("is_active", True).single()


def get_active_portfolio(client: Any, columns: str = "*") -> dict[str, Any] | None:
    """Fetch the active portfolio row, or None when it has not been configured.

    Rules (defect S2):
    - 0 active rows  → returns None (portfolio not yet configured)
    - 1 active row   → returns that row as dict
    - >1 active rows → raises RuntimeError (data integrity violation, fail-closed)

    No silent fallback: a failed portfolio read must propagate. Callers are
    required to fail closed (reject the trade), never to fall back to
    defaults. Silent failure here previously turned into heat=0 -> "cool"
    -> trade approval during a database outage.
    """
    result = client.table("portfolio").select(columns).eq("is_active", True).execute()
    data = getattr(result, "data", None) or []
    if isinstance(data, dict):
        # .single() style response already unwrapped by Supabase client
        return data
    if not isinstance(data, list):
        return None
    if len(data) == 0:
        return None
    if len(data) == 1:
        return data[0]
    # Multiple active portfolios: data integrity violation — fail closed
    ids = [str(row.get("id", "?")) for row in data[:5]]
    raise RuntimeError(
        f"Data integrity violation: {len(data)} active portfolios found "
        f"(expected exactly 1). Portfolio IDs: {ids}. "
        "Resolve duplicate is_active=True rows before trading resumes."
    )
