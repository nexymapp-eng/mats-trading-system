"""Typed narrowing helpers for postgrest (supabase-py) responses.

postgrest-py 2.x types ``APIResponse.data`` as ``List[JSON]`` where ``JSON``
is a recursive union (``None | bool | int | float | str | Sequence[JSON] |
Mapping[str, JSON]``). Rows returned by ``.select()`` queries are always
JSON objects, but the static type is the whole union, so every row access
explodes into ~6 pyright union-member errors.

These helpers centralize the narrowing so call sites stay honest and
type-clean without ``# type: ignore``. Adopt them incrementally in agents'
modules (tracked as F18-1 in SESSION_FINDINGS.md).
"""

from __future__ import annotations

from typing import Any


def row_dict(value: object) -> dict[str, Any]:
    """Narrow a single JSON value to a row dict.

    Raises ``TypeError`` for non-object values (defensive: PostgREST rows
    are always JSON objects, so this only fires on genuine anomalies).
    """
    if isinstance(value, dict):
        return dict(value)
    raise TypeError(f"Expected a JSON object row, got {type(value).__name__}")


def rows_of(data: object) -> list[dict[str, Any]]:
    """Narrow ``APIResponse.data`` (``List[JSON]``) to a list of row dicts.

    Accepts ``None``/empty (returns ``[]``) and single-object payloads
    (``.single()`` responses) for uniform handling. Non-dict list members
    are skipped defensively.
    """
    if data is None:
        return []
    if isinstance(data, list):
        return [dict(r) for r in data if isinstance(r, dict)]
    return [row_dict(data)]
