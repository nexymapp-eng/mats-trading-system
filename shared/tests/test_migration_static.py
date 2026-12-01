from pathlib import Path

MISSING_TABLES_MIGRATION = (
    Path(__file__).resolve().parents[2]
    / "supabase"
    / "migrations"
    / "20260629000001_create_missing_tables.sql"
)

SESSION11_MIGRATION = (
    Path(__file__).resolve().parents[2]
    / "supabase"
    / "migrations"
    / "20260828000001_session11_schema_integrity.sql"
)

EXPECTED_RLS_TABLES = {
    "api_keys",
    "pending_entries",
    "broker_execution_log",
    "api_access_log",
    "funding_rate_cache",
    "mtf_reports",
    "asset_correlations",
    "strategy_recommendations",
}


def test_missing_tables_migration_enables_rls() -> None:
    sql = MISSING_TABLES_MIGRATION.read_text(encoding="utf-8")
    for table_name in EXPECTED_RLS_TABLES:
        assert f"ALTER TABLE {table_name} ENABLE ROW LEVEL SECURITY;" in sql


def test_session11_migration_exists() -> None:
    """SESSION 11 migration file must exist."""
    assert SESSION11_MIGRATION.exists(), (
        f"SESSION 11 migration not found: {SESSION11_MIGRATION}"
    )


def test_session11_revokes_anon_insert_risk_tables() -> None:
    """M16: SESSION 11 migration must revoke INSERT from anon on risk tables."""
    sql = SESSION11_MIGRATION.read_text(encoding="utf-8")
    for table in ("risk_assessments", "trade_cooldowns", "smart_exit_signals"):
        assert table in sql, (
            f"risk table '{table}' not mentioned in SESSION 11 migration"
        )
    assert "REVOKE INSERT" in sql, "REVOKE INSERT not found in SESSION 11 migration"


def test_session11_fixes_cascade_to_restrict() -> None:
    """SM7: SESSION 11 migration must change ON DELETE CASCADE → RESTRICT for trades.asset_id."""
    sql = SESSION11_MIGRATION.read_text(encoding="utf-8")
    assert "ON DELETE RESTRICT" in sql, (
        "ON DELETE RESTRICT not found — SM7 fix missing from SESSION 11 migration"
    )
    assert "trades_asset_id_fkey" in sql, (
        "trades_asset_id_fkey not mentioned — SM7 fix may be incomplete"
    )


def test_session11_adds_news_dedupe_unique_index() -> None:
    """NS5: SESSION 11 migration must create UNIQUE index on news_items.dedupe_key."""
    sql = SESSION11_MIGRATION.read_text(encoding="utf-8")
    assert "CREATE UNIQUE INDEX" in sql, (
        "UNIQUE INDEX not found — NS5 fix missing from SESSION 11 migration"
    )
    assert "dedupe_key" in sql, "dedupe_key not mentioned in SESSION 11 migration"


def test_session11_adds_performance_metrics_uniqueness() -> None:
    """performance_metrics must get UNIQUE(portfolio_id, period, period_start)."""
    sql = SESSION11_MIGRATION.read_text(encoding="utf-8")
    assert "perf_metrics_portfolio_period_start_uq" in sql, (
        "Unique constraint name missing from SESSION 11 migration"
    )


def test_session11_adds_composite_indexes() -> None:
    """SM11: SESSION 11 migration must add composite indexes on hot paths."""
    sql = SESSION11_MIGRATION.read_text(encoding="utf-8")
    expected_indexes = [
        "idx_trades_status_closed_at",
        "idx_system_alerts_unread_severity",
        "idx_agent_status_history_agent_time",
        "idx_app_logs_level_agent_time",
        "idx_pending_entries_symbol_expires",
    ]
    for idx in expected_indexes:
        assert idx in sql, f"Composite index '{idx}' missing from SESSION 11 migration"


def test_session11_adds_asset_correlations_canonical_pair() -> None:
    """asset_correlations mirror-pair uniqueness must be added."""
    sql = SESSION11_MIGRATION.read_text(encoding="utf-8")
    assert "idx_asset_corr_canonical_pair" in sql, (
        "Canonical pair index missing from SESSION 11 migration"
    )
    assert "LEAST" in sql and "GREATEST" in sql, (
        "LEAST/GREATEST normalisation missing — canonical pair index may be wrong"
    )


def test_session11_notifies_pgrst() -> None:
    """SESSION 11 migration must notify PostgREST to reload schema."""
    sql = SESSION11_MIGRATION.read_text(encoding="utf-8")
    assert "NOTIFY pgrst" in sql, "NOTIFY pgrst missing from SESSION 11 migration"


def test_session11_aligns_news_dedupe_trigger_with_python() -> None:
    """NS5: the dedupe trigger must normalise URLs exactly like the Python side.

    Python's _normalize_news_url strips the query string and fragment and
    removes trailing slashes; the old trigger stored the raw lowercased URL,
    so the key Python looked up never matched the key the DB stored.
    """
    sql = SESSION11_MIGRATION.read_text(encoding="utf-8")
    assert "set_news_items_dedupe_fields" in sql, (
        "SESSION 11 migration must redefine set_news_items_dedupe_fields"
    )
    assert "position('?' IN" in sql, "query-string stripping missing from trigger"
    assert "position('#' IN" in sql, "fragment stripping missing from trigger"
    assert "regexp_replace" in sql, "trailing-slash normalisation missing from trigger"


def test_session11_dedupes_before_unique_constraints() -> None:
    """Unique constraints/indexes must be preceded by dedupe backfills.

    ADD CONSTRAINT / CREATE UNIQUE INDEX fail the whole migration when
    duplicate rows already exist, so the dedupe DELETE must run first.
    """
    sql = SESSION11_MIGRATION.read_text(encoding="utf-8")
    perf_delete = sql.find("DELETE FROM public.performance_metrics a")
    perf_constraint = sql.find("ADD CONSTRAINT perf_metrics_portfolio_period_start_uq")
    assert perf_delete != -1 and perf_constraint != -1
    assert perf_delete < perf_constraint, (
        "performance_metrics dedupe must run before ADD CONSTRAINT"
    )
    corr_delete = sql.find("DELETE FROM public.asset_correlations a")
    corr_index = sql.find(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_asset_corr_canonical_pair"
    )
    assert corr_delete != -1 and corr_index != -1
    assert corr_delete < corr_index, (
        "asset_correlations dedupe must run before CREATE UNIQUE INDEX"
    )
