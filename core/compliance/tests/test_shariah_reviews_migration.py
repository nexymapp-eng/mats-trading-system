"""Structural tests for the shariah_reviews migration (P0-12, steps 2/4).

Static gates only — no database, no Docker (the live application lands in
P0-14): the §14.3 item 5 table must be present verbatim (columns, types,
status CHECK), the file must be idempotent and append-only, and the §7.5
seed must carry the right statuses with ZERO 'approved' rows — the R8
proof that nothing is human-approved until a human approves it
(MEM-026: these gates read the whole file including comments).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
MIGRATIONS_DIR = REPO_ROOT / "db" / "migrations"
MIGRATION_GLOB = "*_shariah_reviews.sql"
MIGRATION_FILES: list[Path] = sorted(MIGRATIONS_DIR.glob(MIGRATION_GLOB))

FORBIDDEN_TOKENS: tuple[str, ...] = ("anon", "grant", "policy", "create role")

# §7.5 start list — the documented statuses of the automated seed.
NEEDS_REVIEW_SYMBOLS: frozenset[str] = frozenset(
    {"AAPL", "MSFT", "NVDA", "AMD", "XOM", "CVX", "KO", "PEP"}
)
REJECTED_SYMBOLS: frozenset[str] = frozenset({"JPM", "BAC"})
SEED_DATE = "2026-09-12"
SOURCE_ANCHOR = "docs/MATS-Go-Live-Master-Plan.md#7.5"
SEED_REVIEWER = "system:P0-12"


def _migration_path() -> Path:
    assert len(MIGRATION_FILES) == 1, (
        f"expected exactly one {MIGRATION_GLOB} under db/migrations, "
        f"found {len(MIGRATION_FILES)}"
    )
    return MIGRATION_FILES[0]


def _migration_sql() -> str:
    return _migration_path().read_text(encoding="utf-8")


def _seed_pairs() -> list[tuple[str, str]]:
    return re.findall(
        r"\('([A-Z]+)',\s*'(approved|rejected|needs_review)'", _migration_sql()
    )


def test_migration_file_exists_with_plan_naming() -> None:
    path = _migration_path()
    assert re.fullmatch(r"\d{14}_shariah_reviews\.sql", path.name), path.name


def test_migration_name_sorts_after_the_previous_core_migration() -> None:
    assert _migration_path().name > "20260912130000_optimistic_lock_version.sql"


def test_table_created_idempotently() -> None:
    sql = _migration_sql()
    assert "CREATE TABLE IF NOT EXISTS shariah_reviews" in sql
    bare = re.findall(r"CREATE TABLE (?!IF NOT EXISTS)\S+", sql)
    assert bare == [], f"non-idempotent CREATE TABLE found: {bare}"


def test_no_non_append_only_statements() -> None:
    """§11.2 spirit: this file CREATEs and INSERTs only — the seed must
    never overwrite a pre-existing status (ON CONFLICT DO NOTHING)."""
    sql = _migration_sql()
    for verb in ("UPDATE ", "DELETE ", "ALTER ", "DROP ", "TRUNCATE "):
        assert verb not in sql, f"append-only violation: {verb!r} present"
    assert "ON CONFLICT (symbol) DO NOTHING" in sql


@pytest.mark.parametrize("token", FORBIDDEN_TOKENS)
def test_zero_forbidden_security_tokens(token: str) -> None:
    sql = _migration_sql().lower()
    assert token not in sql, (
        f"forbidden security token {token!r} present in {_migration_path().name}"
    )


def test_columns_verbatim_per_plan_schema() -> None:
    """§14.3 item 5, column by column (H3: copied from the source doc)."""
    match = re.search(
        r"CREATE TABLE IF NOT EXISTS shariah_reviews \((.*?)\);",
        _migration_sql(),
        re.DOTALL,
    )
    assert match is not None, "missing CREATE TABLE IF NOT EXISTS shariah_reviews"
    block = match.group(1)
    for fragment in (
        "symbol TEXT PRIMARY KEY",
        "status TEXT NOT NULL",
        "debt_ratio DECIMAL(8,4)",
        "non_haram_income_ratio DECIMAL(8,4)",
        "source_url TEXT NOT NULL",
        "reviewed_by TEXT NOT NULL",
        "reviewed_at TIMESTAMPTZ DEFAULT now()",
        "next_review_due DATE NOT NULL",
    ):
        assert fragment in block, f"missing verbatim fragment: {fragment}"


def test_status_check_constraint_matches_plan_domain() -> None:
    """The §14.3 CHECK: approved / rejected / needs_review — the exact
    domain the gate (core/compliance/gate.py) dispatches on."""
    normalized = " ".join(_migration_sql().split())
    assert (
        "status TEXT NOT NULL CHECK (status IN ('approved', 'rejected', 'needs_review'))"
        in normalized
    )


def test_seed_covers_the_full_start_list_with_correct_statuses() -> None:
    pairs = _seed_pairs()
    by_status: dict[str, set[str]] = {
        "approved": set(),
        "rejected": set(),
        "needs_review": set(),
    }
    for symbol, status in pairs:
        by_status[status].add(symbol)
    assert by_status["needs_review"] == NEEDS_REVIEW_SYMBOLS
    assert by_status["rejected"] == REJECTED_SYMBOLS
    assert {symbol for symbol, _ in pairs} == NEEDS_REVIEW_SYMBOLS | REJECTED_SYMBOLS


def test_seed_contains_zero_approved_rows() -> None:
    """R8 proof: the automated seed never approves anything — an
    'approved' status can only be written by a documented human review."""
    pairs = _seed_pairs()
    assert len(pairs) == 10
    assert all(status != "approved" for _, status in pairs)


def test_seed_rows_carry_evidence_pointer_reviewer_and_due_date() -> None:
    """Every seed tuple must carry the §7.5 evidence anchor, the automated
    seed reviewer marker, and the immediate-due date — parsed from the
    VALUES rows themselves (comments must not influence the assertion)."""
    rows = re.findall(
        r"\('([A-Z]+)',\s*'(?:approved|rejected|needs_review)',\s*"
        r"'([^']+)',\s*'([^']+)',\s*DATE '([^']+)'\)",
        _migration_sql(),
    )
    assert len(rows) == 10
    for _symbol, source, reviewer, due in rows:
        assert source == SOURCE_ANCHOR
        assert reviewer == SEED_REVIEWER
        assert due == SEED_DATE
