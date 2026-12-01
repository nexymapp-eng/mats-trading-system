"""Test double for the order-store client seam of ``BrokerExecutionAdapter``.

``BrokerExecutionAdapter._store_client`` resolves the order-store client from
the ``supabase_client`` constructor argument. Injecting the client built here
lets unit tests drive the real write-ahead persistence logic in
``agents.broker_execution.order_store`` (upsert dedupe + optimistic versioning)
fully in memory, so the gateway-classification paths under test are actually
reached — mirroring production, where a real database backs ``broker_orders``.

Emulated write semantics of the real backend:
- a duplicate-key write with ``ignore_duplicates`` yields an empty data list
  (the store then re-reads the existing row and never re-submits);
- an update filtered by a stale version yields an empty data list
  (the optimistic-lock conflict path).
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock


def _matches(row: dict[str, Any], filters: list[tuple[str, Any]]) -> bool:
    return all(row.get(column) == value for column, value in filters)


def make_fake_order_store_client() -> Any:
    """Build an in-memory order-store client compatible with ``order_store``.

    Implements only the fluent surface ``order_store`` exercises: chained
    ``select/insert/upsert/update`` with ``eq/in_`` filters and ``execute()``
    returning a result object carrying ``.data``.
    """
    tables: dict[str, list[dict[str, Any]]] = {}

    def _run_request(req: dict[str, Any]) -> MagicMock:
        rows = tables.setdefault(req["name"], [])
        op = req["op"]
        payload = req["payload"] or {}
        filters = req["filters"]
        data: list[dict[str, Any]] = []
        if op == "select":
            data = [dict(row) for row in rows if _matches(row, filters)]
        elif op == "insert":
            rows.append(dict(payload))
            data = [dict(payload)]
        elif op == "upsert":
            conflict = req["conflict"]
            existing = None
            if conflict is not None:
                existing = next(
                    (row for row in rows if row.get(conflict) == payload.get(conflict)),
                    None,
                )
            if existing is not None:
                if req["ignore_duplicates"]:
                    data = []
                else:
                    existing.update(payload)
                    data = [dict(existing)]
            else:
                row = dict(payload)
                row.setdefault("version", 1)
                rows.append(row)
                data = [dict(row)]
        elif op == "update":
            for row in rows:
                if _matches(row, filters):
                    row.update(payload)
                    data.append(dict(row))
        result = MagicMock(name="order_store_result")
        result.data = data
        return result

    def _table(name: str) -> MagicMock:
        req: dict[str, Any] = {
            "name": name,
            "op": None,
            "payload": None,
            "conflict": None,
            "ignore_duplicates": False,
            "filters": [],
        }
        builder = MagicMock(name="order_store_builder")

        def _select(*_args: Any, **_kwargs: Any) -> MagicMock:
            # A select chained after a write is a returning-modifier, not a
            # new operation — the pending op must survive it.
            if req["op"] is None:
                req["op"] = "select"
            return builder

        def _insert(write_payload: dict[str, Any], **_kwargs: Any) -> MagicMock:
            req["op"] = "insert"
            req["payload"] = dict(write_payload)
            return builder

        def _upsert(
            write_payload: dict[str, Any],
            *,
            on_conflict: str | None = None,
            ignore_duplicates: bool = False,
            **_kwargs: Any,
        ) -> MagicMock:
            req["op"] = "upsert"
            req["payload"] = dict(write_payload)
            req["conflict"] = on_conflict
            req["ignore_duplicates"] = ignore_duplicates
            return builder

        def _update(write_payload: dict[str, Any], **_kwargs: Any) -> MagicMock:
            req["op"] = "update"
            req["payload"] = dict(write_payload)
            return builder

        def _eq(column: str, value: Any) -> MagicMock:
            req["filters"].append((column, value))
            return builder

        def _in(column: str, values: list[Any]) -> MagicMock:
            req["filters"].append((column, list(values)))
            return builder

        builder.select.side_effect = _select
        builder.insert.side_effect = _insert
        builder.upsert.side_effect = _upsert
        builder.update.side_effect = _update
        builder.eq.side_effect = _eq
        builder.in_.side_effect = _in
        builder.execute.side_effect = lambda *_args, **_kwargs: _run_request(req)
        return builder

    client = MagicMock(name="FakeSupabaseOrderClient")
    client.table.side_effect = _table
    # Direct read access for test assertions on persisted rows.
    client.tables = tables
    return client
