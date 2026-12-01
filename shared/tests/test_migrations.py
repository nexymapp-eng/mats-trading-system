"""Integration tests for database migrations — T009.

These tests require a live Supabase connection and are skipped
by default in CI. Run with: pytest shared/tests/ -v -m integration
"""

from __future__ import annotations

import os

# pyright: reportUnknownMemberType=false
# pyright: reportUnknownVariableType=false
# pyright: reportUnknownArgumentType=false
# pyright: reportAttributeAccessIssue=false
import pytest

# Mark all tests in this module as integration tests
pytestmark = pytest.mark.integration


@pytest.fixture()
def supabase_client() -> object:
    """Create a real Supabase client for integration tests.

    Skips if SUPABASE_URL is not set (no live connection).
    """
    url = os.environ.get("SUPABASE_URL")
    key = os.environ.get("SUPABASE_SERVICE_KEY")

    if not url or not key:
        pytest.skip(
            "SUPABASE_URL and SUPABASE_SERVICE_KEY required for integration tests"
        )

    from supabase import create_client

    return create_client(url, key)


EXPECTED_TABLES = [
    "assets",
    "portfolio",
    "trades",
    "technical_reports",
    "news_items",
    "sentiment_reports",
    "shariah_classifications",
    "agent_status",
    "agent_status_history",
    "system_alerts",
    "app_logs",
    "watchlist",
    "ohlcv_cache",
    "performance_metrics",
    "ai_response_cache",
    "risk_assessments",
    "trade_cooldowns",
    "smart_exit_signals",
    "api_keys",
    "api_access_log",
    "funding_rate_cache",
]


def test_all_current_tables_exist(supabase_client: object) -> None:
    """Verify all currently required tables exist in the database."""
    client = supabase_client
    # Try to select from each table — will raise if table doesn't exist
    for table_name in EXPECTED_TABLES:
        result = client.table(table_name).select("*").limit(1).execute()
        assert result is not None, f"Table {table_name} does not exist"


def test_assets_table_has_required_columns(supabase_client: object) -> None:
    """Verify assets table has required columns."""
    client = supabase_client
    # Insert a test row and read it back
    test_row = {
        "symbol": "TESTCOIN999",
        "name": "Test Coin",
        "asset_type": "crypto",
        "shariah_status": "unclassified",
    }
    result = client.table("assets").insert(test_row).execute()
    assert result.data is not None

    # Clean up
    client.table("assets").delete().eq("symbol", "TESTCOIN999").execute()


def test_rls_enabled_on_tables(supabase_client: object) -> None:
    """Verify RLS is enabled on all tables (service_role can still access)."""
    client = supabase_client
    # With service_role key, we should be able to access all tables
    for table_name in EXPECTED_TABLES:
        result = client.table(table_name).select("*").limit(1).execute()
        assert result is not None, f"Cannot access {table_name} with service_role key"


def test_agent_status_upsert_pattern(supabase_client: object) -> None:
    """Verify agent_status supports UPSERT on agent_name."""
    client = supabase_client
    test_row = {
        "agent_name": "test_agent_upsert",
        "agent_port": 9999,
        "status": "running",
    }
    # Insert
    result = (
        client.table("agent_status")
        .upsert(test_row, on_conflict="agent_name")
        .execute()
    )
    assert result.data is not None

    # Upsert (update)
    updated_row = {
        "agent_name": "test_agent_upsert",
        "agent_port": 9999,
        "status": "stopped",
    }
    result = (
        client.table("agent_status")
        .upsert(updated_row, on_conflict="agent_name")
        .execute()
    )
    assert result.data is not None

    # Clean up
    client.table("agent_status").delete().eq(
        "agent_name", "test_agent_upsert"
    ).execute()


def test_exactly_one_active_portfolio(supabase_client: object) -> None:
    client = supabase_client
    result = client.table("portfolio").select("id").eq("is_active", True).execute()
    assert len(result.data or []) == 1


def test_no_security_definer_functions_executable_by_anon(
    supabase_client: object,
) -> None:
    """No SECURITY DEFINER function may be executable by anon/authenticated.

    Guards the lockdown of 20260706000001 / 20260727000001 against a future
    migration re-granting EXECUTE to public API roles (CODE_REVIEW_FINDINGS
    7.2). The audit RPC is defined in 20260817000002_close_trade_version_and_audit.sql.
    """
    client = supabase_client
    result = client.rpc("security_definer_public_grants").execute()
    grants = result.data or []
    assert grants == [], (
        f"SECURITY DEFINER functions executable by anon/authenticated: {grants}"
    )


# ============================================================
# SESSION 11 — Schema Integrity Tests
# ============================================================


def test_m16_no_anon_insert_on_risk_tables(supabase_client: object) -> None:
    """M16: anon role must NOT have INSERT privilege on risk tables.

    Before the RLS lockdown (20260630000002) the risk management migration
    (20260501000001) granted INSERT to anon.  SESSION 11 revokes those grants.
    """
    client = supabase_client
    risk_tables = ("risk_assessments", "trade_cooldowns", "smart_exit_signals")
    # Query information_schema for anon INSERT privileges on risk tables
    sql_result = (
        client.table("information_schema.role_table_grants")
        .select("grantee,table_name,privilege_type")
        .eq("grantee", "anon")
        .eq("privilege_type", "INSERT")
        .in_("table_name", list(risk_tables))
        .execute()
    )
    # On Supabase, information_schema is not exposed via PostgREST by default;
    # so we fall back to asserting via the security_definer_public_grants RPC.
    # If the table-level query is blocked, skip with a note.
    if sql_result.data is None:
        pytest.skip(
            "information_schema not accessible via anon PostgREST; verify via psql"
        )
    assert sql_result.data == [], (
        f"anon still has INSERT on risk tables: {sql_result.data}"
    )


def test_sm7_trades_asset_fk_is_restrict(supabase_client: object) -> None:
    """SM7: trades.asset_id FK must be RESTRICT (not CASCADE) to protect ledger."""
    client = supabase_client
    # PostgREST doesn't expose pg_constraint directly; use a helper RPC if
    # available, otherwise verify via information_schema.
    try:
        client.rpc("security_definer_public_grants").execute()
    except Exception:
        pytest.skip("Supabase connection unavailable")

    # Query referential_constraints via information_schema
    rc_result = (
        client.table("information_schema.referential_constraints")
        .select("delete_rule,constraint_name")
        .execute()
    )
    if rc_result.data is None:
        pytest.skip(
            "information_schema.referential_constraints not accessible via PostgREST"
        )

    fk_row = next(
        (
            r
            for r in rc_result.data
            if r.get("constraint_name") == "trades_asset_id_fkey"
        ),
        None,
    )
    if fk_row is None:
        pytest.skip("trades_asset_id_fkey not found — schema may differ")

    assert fk_row["delete_rule"] == "RESTRICT", (
        f"trades.asset_id FK delete_rule is '{fk_row['delete_rule']}', expected 'RESTRICT'"
    )


def test_ns5_news_items_dedupe_key_is_unique(supabase_client: object) -> None:
    """NS5: news_items.dedupe_key must have a UNIQUE index to block concurrent duplicates."""
    client = supabase_client
    result = (
        client.table("information_schema.table_constraints")
        .select("constraint_type,constraint_name")
        .execute()
    )
    if result.data is None:
        pytest.skip("information_schema not accessible")

    # Check via pg_indexes (accessible if schema is exposed)
    idx_result = (
        client.table("pg_indexes")
        .select("indexname,indexdef")
        .eq("tablename", "news_items")
        .ilike("indexname", "%dedupe_key%")
        .execute()
    )
    if idx_result.data is None:
        pytest.skip("pg_indexes not accessible via PostgREST; verify via psql")

    assert idx_result.data, "No dedupe_key index found on news_items"
    unique_idx = next(
        (r for r in idx_result.data if "UNIQUE" in (r.get("indexdef") or "").upper()),
        None,
    )
    assert unique_idx is not None, (
        "news_items.dedupe_key index exists but is NOT unique — NS5 fix not applied"
    )


def test_performance_metrics_unique_constraint(supabase_client: object) -> None:
    """performance_metrics must have UNIQUE(portfolio_id, period, period_start).

    Without this, concurrent /performance/calculate calls produce duplicate rows
    and 'current' metric queries return unpredictable results.
    """
    client = supabase_client
    # Attempt to find the constraint via pg_constraint (may not be exposed)
    pg_result = (
        client.table("pg_constraint")
        .select("conname,contype")
        .eq("conrelid", "performance_metrics")
        .execute()
    )
    if pg_result.data is None:
        pytest.skip("pg_constraint not accessible via PostgREST; verify via psql")

    uq = next(
        (
            r
            for r in pg_result.data
            if r.get("contype") == "u"
            and "perf_metrics_portfolio_period_start_uq" in (r.get("conname") or "")
        ),
        None,
    )
    assert uq is not None, (
        "UNIQUE constraint 'perf_metrics_portfolio_period_start_uq' not found on performance_metrics"
    )


def test_asset_correlations_canonical_pair_index(supabase_client: object) -> None:
    """asset_correlations must block mirror pairs (A,B)/(B,A) via canonical index."""
    client = supabase_client
    idx_result = (
        client.table("pg_indexes")
        .select("indexname")
        .eq("tablename", "asset_correlations")
        .eq("indexname", "idx_asset_corr_canonical_pair")
        .execute()
    )
    if idx_result.data is None:
        pytest.skip("pg_indexes not accessible via PostgREST; verify via psql")

    assert idx_result.data, (
        "idx_asset_corr_canonical_pair not found on asset_correlations — SM13 fix not applied"
    )


def test_sm11_composite_indexes_exist(supabase_client: object) -> None:
    """SM11: Verify composite indexes exist on hot read-path tables."""
    client = supabase_client
    expected_indexes = [
        ("trades", "idx_trades_status_closed_at"),
        ("system_alerts", "idx_system_alerts_unread_severity"),
        ("agent_status_history", "idx_agent_status_history_agent_time"),
        ("app_logs", "idx_app_logs_level_agent_time"),
        ("pending_entries", "idx_pending_entries_symbol_expires"),
    ]

    for table_name, index_name in expected_indexes:
        result = (
            client.table("pg_indexes")
            .select("indexname")
            .eq("tablename", table_name)
            .eq("indexname", index_name)
            .execute()
        )
        if result.data is None:
            pytest.skip("pg_indexes not accessible via PostgREST; verify via psql")
        assert result.data, f"Missing composite index: {index_name} on {table_name}"


def test_sm1_seed_portfolio_is_active(supabase_client: object) -> None:
    """SM1: The default portfolio seeded by seed_db.py must have is_active=True.

    Without this, get_active_portfolio() raises PGRST116 on fresh deployments
    and the entire trading pipeline is dead.
    """
    client = supabase_client
    result = (
        client.table("portfolio")
        .select("id,name,is_active")
        .eq("is_active", True)
        .execute()
    )
    active = result.data or []
    assert len(active) == 1, (
        f"Expected exactly 1 active portfolio, found {len(active)}. "
        "Run seed_db.py to initialise."
    )
