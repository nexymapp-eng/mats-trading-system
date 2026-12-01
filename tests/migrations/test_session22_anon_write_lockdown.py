"""Integration tests for migration 20260903000001_session22_anon_write_lockdown.sql (F21-1).

F21-1 (Session 21, proven live): role `anon` held INSERT/UPDATE/DELETE/
TRUNCATE table privileges on every MATS table; TRUNCATE bypasses RLS
entirely. Session 22 restored the DB contract:

- anon table-level write privileges revoked on ALL public tables;
- the ONLY anon write path is the column-level UPDATE(system_alerts.is_read)
  grant (dashboard mark-as-read), row-governed by the existing restrictive
  policy anon_mark_alerts_read;
- anon SELECT is kept wherever the dashboard needs it (Session 19 contract).

These tests verify the restored contract through the same gate the dashboard
uses (PostgREST with the anon key), against a live database with the full
migration chain (incl. the Session 22 migration) applied:

- anonymous writes are rejected with 42501 permission denied;
- anonymous SELECT keeps working on dashboard tables;
- anonymous mark-as-read keeps working; changing any other alert column is
  denied.

Static privilege-matrix and default-privilege evidence is captured by the
SQL probe (SESSION_22_REPORT.md) — pg_catalog is not exposed via PostgREST.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from supabase import Client, create_client

# Live-DB tests: deselected by default; run with -m integration (repo pattern).
pytestmark = pytest.mark.integration

MIGRATION_NAME = "20260903000001_session22_anon_write_lockdown.sql"

# Dashboard read paths (anon SELECT policies from 20260629000002).
DASHBOARD_TABLES: tuple[str, ...] = (
    "agent_status",
    "assets",
    "news_items",
    "portfolio",
    "sentiment_reports",
    "shariah_classifications",
    "system_alerts",
    "technical_reports",
    "trades",
    "watchlist",
)


def _env(name: str) -> str:
    import os

    value = os.environ.get(name)
    if not value:
        pytest.skip(f"{name} required for live anon-grant verification")
    return value


@pytest.fixture(scope="module")
def service_client() -> Client:
    return create_client(_env("SUPABASE_URL"), _env("SUPABASE_SERVICE_KEY"))


@pytest.fixture(scope="module")
def anon_client() -> Client:
    return create_client(_env("SUPABASE_URL"), _env("SUPABASE_ANON_KEY"))


@pytest.fixture()
def probe_alert(service_client: Client) -> dict:
    """One unread system_alert owned by the service role for anon probes."""
    row = (
        service_client.table("system_alerts")
        .insert(
            {
                "severity": "info",
                "category": "system",
                "title": "SESSION22-PROBE",
                "message": "temporary anon-grant probe row",
            }
        )
        .execute()
        .data[0]
    )
    yield row
    service_client.table("system_alerts").delete().eq("id", row["id"]).execute()


def test_migration_file_exists() -> None:
    migration = (
        Path(__file__).resolve().parents[2] / "supabase" / "migrations" / MIGRATION_NAME
    )
    assert migration.exists(), f"session22 migration missing: {migration}"


# ---------------------------------------------------------------------------
# F21-1 closed: anonymous writes must fail with permission denied (42501)
# ---------------------------------------------------------------------------


def test_anon_insert_denied(anon_client: Client) -> None:
    with pytest.raises(Exception, match="permission denied"):
        anon_client.table("assets").insert(
            {"symbol": "TESTDENY", "name": "t", "asset_type": "crypto"}
        ).execute()


def test_anon_insert_technical_reports_denied(anon_client: Client) -> None:
    """The exact table used to prove F21-1 in Session 21."""
    with pytest.raises(Exception, match="permission denied"):
        anon_client.table("technical_reports").insert({"symbol": "TESTDENY"}).execute()


def test_anon_update_denied(anon_client: Client) -> None:
    with pytest.raises(Exception, match="permission denied"):
        anon_client.table("assets").update({"name": "x"}).neq("symbol", "ZZZ").execute()


def test_anon_delete_denied(anon_client: Client) -> None:
    with pytest.raises(Exception, match="permission denied"):
        anon_client.table("trades").delete().neq("symbol", "ZZZ").execute()


# ---------------------------------------------------------------------------
# Restored contract: mark-as-read works; other columns/ops do not
# ---------------------------------------------------------------------------


def test_anon_mark_alert_read_still_works(
    anon_client: Client, probe_alert: dict
) -> None:
    result = (
        anon_client.table("system_alerts")
        .update({"is_read": True})
        .eq("id", probe_alert["id"])
        .execute()
    )
    assert result.data is not None


def test_anon_cannot_change_other_alert_fields(
    anon_client: Client, probe_alert: dict
) -> None:
    with pytest.raises(Exception, match="permission denied"):
        anon_client.table("system_alerts").update({"title": "hijacked"}).eq(
            "id", probe_alert["id"]
        ).execute()


def test_anon_cannot_insert_alerts(anon_client: Client) -> None:
    with pytest.raises(Exception, match="permission denied"):
        anon_client.table("system_alerts").insert(
            {
                "severity": "info",
                "category": "system",
                "title": "hijack",
                "message": "hijack",
            }
        ).execute()


# ---------------------------------------------------------------------------
# Restored contract: anon SELECT keeps working on dashboard tables
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("table", DASHBOARD_TABLES)
def test_anon_select_dashboard_tables_work(anon_client: Client, table: str) -> None:
    result = anon_client.table(table).select("*").limit(1).execute()
    assert result.data is not None
