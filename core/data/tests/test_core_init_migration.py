"""Structural tests for the first core-v2 migration (session P0-8, FIX-A5).

Static gates only — no database, no Docker, no I/O beyond reading the SQL
file: the §14.3 items 8-9 tables must be present verbatim, the DDL must be
idempotent, and the security token gate must hold across the whole file
including comments (MEM-026: comments match grep gates).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
MIGRATIONS_DIR = REPO_ROOT / "db" / "migrations"
CORE_INIT_GLOB = "*_core_init.sql"
CORE_INIT_FILES: list[Path] = sorted(MIGRATIONS_DIR.glob(CORE_INIT_GLOB))

FORBIDDEN_TOKENS: tuple[str, ...] = ("anon", "grant", "policy", "create role")

GO_LIVE_COLUMNS: tuple[str, ...] = (
    "item_no",
    "domain",
    "priority",
    "status",
    "evidence_url",
    "params_version",
    "checked_at",
    "checked_by",
)
SYSTEM_STATE_COLUMNS: tuple[str, ...] = ("key", "value", "updated_at")

STATUS_CHECK: str = "status IN ('PASS', 'FAIL', 'PENDING', 'FROZEN')"


def _core_init_path() -> Path:
    assert len(CORE_INIT_FILES) == 1, (
        f"expected exactly one {CORE_INIT_GLOB} under db/migrations, "
        f"found {len(CORE_INIT_FILES)}"
    )
    return CORE_INIT_FILES[0]


def _core_init_sql() -> str:
    return _core_init_path().read_text(encoding="utf-8")


def _table_block(sql: str, table: str) -> str:
    match = re.search(rf"CREATE TABLE IF NOT EXISTS {table} \((.*?)\);", sql, re.DOTALL)
    assert match is not None, f"missing CREATE TABLE IF NOT EXISTS {table}"
    return match.group(1)


def test_core_init_file_exists_with_plan_naming() -> None:
    path = _core_init_path()
    assert re.fullmatch(r"\d{14}_core_init\.sql", path.name), path.name


def test_migration_dir_follows_plan_naming_exclusively() -> None:
    files = sorted(p for p in MIGRATIONS_DIR.iterdir() if p.is_file())
    assert files, "db/migrations must not be empty"
    for path in files:
        assert re.fullmatch(r"\d{14}_[a-z0-9_]+\.sql", path.name), path.name


@pytest.mark.parametrize("table", ["go_live_checklist", "system_state"])
def test_both_core_tables_created_idempotently(table: str) -> None:
    sql = _core_init_sql()
    assert f"CREATE TABLE IF NOT EXISTS {table}" in sql


def test_no_non_idempotent_create_table() -> None:
    bare = re.findall(r"CREATE TABLE (?!IF NOT EXISTS)\S+", _core_init_sql())
    assert bare == [], f"non-idempotent CREATE TABLE found: {bare}"


@pytest.mark.parametrize("token", FORBIDDEN_TOKENS)
def test_zero_forbidden_security_tokens(token: str) -> None:
    sql = _core_init_sql().lower()
    assert token not in sql, (
        f"forbidden security token {token!r} present in {_core_init_path().name}"
    )


def test_go_live_checklist_columns_verbatim() -> None:
    block = _table_block(_core_init_sql(), "go_live_checklist")
    for column in GO_LIVE_COLUMNS:
        assert re.search(rf"\b{column}\b", block), f"missing column {column}"
    assert "item_no SMALLINT PRIMARY KEY" in block
    assert "checked_at TIMESTAMPTZ" in block
    assert STATUS_CHECK in block


def test_system_state_columns_verbatim() -> None:
    block = _table_block(_core_init_sql(), "system_state")
    for column in SYSTEM_STATE_COLUMNS:
        assert re.search(rf"\b{column}\b", block), f"missing column {column}"
    assert "key TEXT PRIMARY KEY" in block
    assert "value JSONB NOT NULL" in block
    assert "updated_at TIMESTAMPTZ DEFAULT now()" in block
