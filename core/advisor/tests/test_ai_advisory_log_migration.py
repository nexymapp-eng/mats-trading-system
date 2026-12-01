"""Structural tests for the ai_advisory_log migration (P0-13, FIX-A9).

Static gates only — no database, no Docker (the live application lands in
P0-14): the §14.3 item 6 table must be present verbatim (columns, types),
the file must be idempotent and append-only, and no security-sensitive
token may appear (same gate set as the P0-12 migration tests; MEM-026:
these gates read the whole file including comments).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
MIGRATIONS_DIR = REPO_ROOT / "db" / "migrations"
MIGRATION_GLOB = "*_ai_advisory_log.sql"
MIGRATION_FILES: list[Path] = sorted(MIGRATIONS_DIR.glob(MIGRATION_GLOB))

FORBIDDEN_TOKENS: tuple[str, ...] = ("anon", "grant", "policy", "create role")


def _migration_path() -> Path:
    assert len(MIGRATION_FILES) == 1, (
        f"expected exactly one {MIGRATION_GLOB} under db/migrations, "
        f"found {len(MIGRATION_FILES)}"
    )
    return MIGRATION_FILES[0]


def _migration_sql() -> str:
    return _migration_path().read_text(encoding="utf-8")


def test_migration_file_exists_with_plan_naming() -> None:
    path = _migration_path()
    assert re.fullmatch(r"\d{14}_ai_advisory_log\.sql", path.name), path.name


def test_migration_name_sorts_after_the_previous_core_migration() -> None:
    assert _migration_path().name > "20260912140000_shariah_reviews.sql"


def test_table_created_idempotently() -> None:
    sql = _migration_sql()
    assert "CREATE TABLE IF NOT EXISTS ai_advisory_log" in sql
    bare = re.findall(r"CREATE TABLE (?!IF NOT EXISTS)\S+", sql)
    assert bare == [], f"non-idempotent CREATE TABLE found: {bare}"


def test_no_non_append_only_statements() -> None:
    """§11.2 spirit: this file CREATEs only — ai_advisory_log is a
    reporting ledger where rows are inserted and never rewritten."""
    sql = _migration_sql()
    for verb in ("UPDATE ", "DELETE ", "ALTER ", "DROP ", "TRUNCATE "):
        assert verb not in sql, f"append-only violation: {verb!r} present"


@pytest.mark.parametrize("token", FORBIDDEN_TOKENS)
def test_zero_forbidden_security_tokens(token: str) -> None:
    sql = _migration_sql().lower()
    assert token not in sql, (
        f"forbidden security token {token!r} present in {_migration_path().name}"
    )


def test_columns_verbatim_per_plan_schema() -> None:
    """§14.3 item 6, column by column (H3: copied from the source doc)."""
    match = re.search(
        r"CREATE TABLE IF NOT EXISTS ai_advisory_log \((.*?)\);",
        _migration_sql(),
        re.DOTALL,
    )
    assert match is not None, "missing CREATE TABLE IF NOT EXISTS ai_advisory_log"
    block = match.group(1)
    for fragment in (
        "id UUID PRIMARY KEY DEFAULT gen_random_uuid()",
        "signal_id UUID",
        "symbol TEXT",
        "advisory_direction TEXT",
        "advisory_confidence DECIMAL(5,2)",
        "why_wrong TEXT",
        "created_at TIMESTAMPTZ DEFAULT now()",
    ):
        assert fragment in block, f"missing verbatim fragment: {fragment}"
