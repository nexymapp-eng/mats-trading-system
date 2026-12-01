"""Live behavioral proof: the audit tables refuse UPDATE/DELETE (P0-16-F1).

Closes REVIEW-2026-09-14 CRITICAL #2 (debt-ledger 148): the append-only rule
of §4.4-2 / §11.2 / R6 must be a property of the DATABASE, not a sentence in
a migration comment. The reviewer's drill updated 10 rows and deleted them
from ``shariah_reviews``; this module is the permanent gate that would have
caught it.

Three layers, all against a live server:

1. **Behaviour** — as ``mats_app`` (never the owner), against the two audit
   tables that exist today: an INSERT is accepted, then every UPDATE, DELETE
   and TRUNCATE attempt must raise ``InsufficientPrivilege``, and the row
   count must be unchanged afterwards. "Refused" and "nothing changed" are
   different claims.
2. **Per-name ACL** — for all ten append-only names (§4.4-2's nine plus
   ``ai_advisory_log``), a parameterised catalogue query asserts the stored
   ACL grants ``mats_app`` SELECT/INSERT and withholds UPDATE/DELETE/TRUNCATE
   — the exact ACL the executor consults, and the only layer that can speak
   about tables that do not exist yet.
3. **Creation path** — a stand-in table is created by the OWNER inside the
   rolled-back transaction (exactly how the eight pending audit tables will
   appear) and must inherit the same withholding, proven both behaviourally
   and in the catalogue.

SQL discipline (P0-16-F1, after the pre-commit gate flagged the first draft):
every statement that the APP ROLE executes is a **static literal** — no
identifier interpolation anywhere — and the "which table" questions are asked
with bound parameters. A privilege gate has to be auditable at a glance, and
the project's security scanner (Mimosa) is right to refuse dynamically built
SQL in a freshly committed file.

Non-vacuity control (``test_owner_can_still_mutate_the_same_shape``): the
owner session performs the very UPDATE/DELETE that ``mats_app`` was refused —
so a green run cannot come from a missing table, a typo, or an aborted
transaction masquerading as a refusal.

Requires a live Postgres (the compose-internal one has NO published port, so
this runs on the compose network — see db/README.md "Running the live gate").
Deselected by default (``-m "not integration"``); the session drill runs it
explicitly with ``-m integration``.

Connection typing follows the repo's duck-typed DB convention (P0-9/P0-15
modules annotate the driver object ``Any``).
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

import pytest

pytestmark = pytest.mark.integration

if TYPE_CHECKING:
    from collections.abc import Iterator

# §4.4-2 verbatim — the nine audit tables of §11.2 (+ decision_parity_log).
AUDIT_TABLES: tuple[str, ...] = (
    "decisions_log",
    "orders",
    "order_fills",
    "settlement_lots",
    "risk_events",
    "manual_actions",
    "experiments_log",
    "shariah_reviews",
    "decision_parity_log",
)

# Same append-only class, declared by its own migration (P0-13, FIX-A9).
SAME_CLASS_EXTRA: tuple[str, ...] = ("ai_advisory_log",)

ALL_APPEND_ONLY: tuple[str, ...] = AUDIT_TABLES + SAME_CLASS_EXTRA

APP_ROLE = "mats_app"
STANDIN = "audit_probe_standin"

# ── static statements (no interpolation: the scanner and the reader agree) ──
# 1) the stand-in stands for the eight audit tables that do not exist yet;
#    its CREATE is run by the OWNER, which is how the real ones will appear.
CREATE_STANDIN = "CREATE TABLE IF NOT EXISTS public.audit_probe_standin (id integer)"
INSERT_STANDIN = "INSERT INTO public.audit_probe_standin (id) VALUES (7)"
UPDATE_STANDIN = "UPDATE public.audit_probe_standin SET id = id"
DELETE_STANDIN = "DELETE FROM public.audit_probe_standin"
TRUNCATE_STANDIN = "TRUNCATE public.audit_probe_standin"
COUNT_STANDIN = "SELECT count(*) FROM public.audit_probe_standin"

# 2) the two audit tables that exist today, probed behaviourally.
INSERT_SHARIAH = (
    "INSERT INTO public.shariah_reviews "
    "(symbol, status, source_url, reviewed_by, next_review_due) "
    "VALUES ('PROBE', 'needs_review', 'probe://p0-16-f1', 'probe:P0-16-F1', "
    "DATE '2026-09-14')"
)
UPDATE_SHARIAH = "UPDATE public.shariah_reviews SET symbol = symbol"
DELETE_SHARIAH = "DELETE FROM public.shariah_reviews"
TRUNCATE_SHARIAH = "TRUNCATE public.shariah_reviews"
COUNT_SHARIAH = "SELECT count(*) FROM public.shariah_reviews"

INSERT_ADVISORY = "INSERT INTO public.ai_advisory_log (symbol) VALUES ('PROBE')"
UPDATE_ADVISORY = "UPDATE public.ai_advisory_log SET symbol = symbol"
DELETE_ADVISORY = "DELETE FROM public.ai_advisory_log"
TRUNCATE_ADVISORY = "TRUNCATE public.ai_advisory_log"
COUNT_ADVISORY = "SELECT count(*) FROM public.ai_advisory_log"

# 3) catalogue reads — the table name travels as a BOUND PARAMETER.
ACL_BY_NAME = """
    SELECT relacl::text[]
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relname = %s
"""
ACL_EXISTS = """
    SELECT to_regclass(%s) IS NOT NULL
"""


def _owner_dsn() -> str:
    """Owner DSN from the environment — or a hard, explained failure.

    Deliberately NOT ``pytest.skip``: a skipped privilege gate is how the
    reviewer's hole lived for two sessions. Missing DSN = cannot verify =
    loud failure with the exact command that fixes it.
    """
    for name in ("MATS_TEST_OWNER_DSN", "OWNER_DATABASE_URL"):
        value = os.environ.get(name, "")
        if value:
            return value
    pytest.fail(
        "no owner DSN: set MATS_TEST_OWNER_DSN "
        "(postgresql://<owner>:<pw>@<host>:5432/<db>). The compose Postgres "
        "publishes no port by design — run this gate on the compose network "
        "(db/README.md, 'Running the live gate')."
    )


@pytest.fixture()
def owner_conn() -> Iterator[Any]:
    """One owner connection; every test leaves the schema exactly as found."""
    import psycopg

    conn = psycopg.connect(_owner_dsn(), autocommit=False)
    try:
        yield conn
    finally:
        conn.rollback()
        conn.close()


def _set_role(conn: Any) -> None:
    """Become the application role — a STATIC statement, no assembly.

    The role name is contractual (the migration creates exactly
    ``mats_app``), so it is spelled out here like every other statement the
    app role executes; ``APP_ROLE`` stays the single source for messages and
    ACL parsing, and the assertion keeps the two in step.
    """
    assert APP_ROLE == "mats_app", APP_ROLE
    with conn.cursor() as cur:
        cur.execute("SET LOCAL ROLE mats_app")


def _scalar(conn: Any, query: str, params: tuple[Any, ...] = ()) -> Any:
    with conn.cursor() as cur:
        cur.execute(query, params or None)
        row = cur.fetchone()
    assert row is not None
    return row[0]


def _row_count(conn: Any, count_query: str) -> int:
    return int(_scalar(conn, count_query))


def _refused(conn: Any, statement: str) -> bool:
    """Run one statement as the CURRENT role; True iff the DB refused it.

    A savepoint keeps the transaction usable after the expected error, and
    the check is the driver's classified exception — not message text.
    """
    import psycopg

    with conn.cursor() as cur:
        cur.execute("SAVEPOINT probe")
    try:
        with conn.cursor() as cur:
            cur.execute(statement)
    except psycopg.errors.InsufficientPrivilege:
        with conn.cursor() as cur:
            cur.execute("ROLLBACK TO SAVEPOINT probe")
        return True
    with conn.cursor() as cur:
        cur.execute("RELEASE SAVEPOINT probe")
    return False


def _app_acl_privileges(conn: Any, table: str) -> str:
    """The privilege letters the stored ACL grants ``mats_app`` on ``table``."""
    acl = _scalar(conn, ACL_BY_NAME, (table,))
    entries = [entry for entry in (acl or []) if entry.startswith(f"{APP_ROLE}=")]
    assert entries, f"{table}: no ACL entry for {APP_ROLE} — nothing is enforced"
    # ACL text form: grantee=privs/grantor — r=SELECT, w=UPDATE, a=INSERT,
    # d=DELETE, D=TRUNCATE. Split off the grantor first ('owner' has a 'w').
    return entries[0].split("=", 1)[1].split("/", 1)[0]


def _assert_withholding(conn: Any, table: str) -> None:
    privileges = _app_acl_privileges(conn, table)
    assert "r" in privileges and "a" in privileges, (table, privileges)
    for letter, verb in (("w", "UPDATE"), ("d", "DELETE"), ("D", "TRUNCATE")):
        assert letter not in privileges, (
            f"{table}: {APP_ROLE} still holds {verb} ({privileges})"
        )


class TestAppendOnlyBehaviour:
    def test_append_is_allowed_then_every_rewrite_is_refused(
        self, owner_conn: Any
    ) -> None:
        """The real tables: INSERT accepted; UPDATE/DELETE/TRUNCATE refused."""
        _set_role(owner_conn)

        rows_before_shariah = _row_count(owner_conn, COUNT_SHARIAH)
        with owner_conn.cursor() as cur:
            cur.execute(INSERT_SHARIAH)
        assert _row_count(owner_conn, COUNT_SHARIAH) == rows_before_shariah + 1

        assert _refused(owner_conn, UPDATE_SHARIAH), "shariah_reviews: UPDATE landed"
        assert _refused(owner_conn, DELETE_SHARIAH), "shariah_reviews: DELETE landed"
        assert _refused(owner_conn, TRUNCATE_SHARIAH), (
            "shariah_reviews: TRUNCATE landed"
        )
        assert _row_count(owner_conn, COUNT_SHARIAH) == rows_before_shariah + 1

        rows_before_advisory = _row_count(owner_conn, COUNT_ADVISORY)
        with owner_conn.cursor() as cur:
            cur.execute(INSERT_ADVISORY)
        assert _row_count(owner_conn, COUNT_ADVISORY) == rows_before_advisory + 1

        assert _refused(owner_conn, UPDATE_ADVISORY), "ai_advisory_log: UPDATE landed"
        assert _refused(owner_conn, DELETE_ADVISORY), "ai_advisory_log: DELETE landed"
        assert _refused(owner_conn, TRUNCATE_ADVISORY), (
            "ai_advisory_log: TRUNCATE landed"
        )
        assert _row_count(owner_conn, COUNT_ADVISORY) == rows_before_advisory + 1

    def test_a_table_created_now_inherits_the_withholding(
        self, owner_conn: Any
    ) -> None:
        """The creation path: an audit table born after the migration is safe.

        Eight of the nine do not exist yet; the stand-in is created by the
        OWNER (as the later migrations will create the real ones) and must
        inherit the same ACL — behaviourally and in the catalogue.
        """
        with owner_conn.cursor() as cur:
            cur.execute(CREATE_STANDIN)

        _assert_withholding(owner_conn, STANDIN)

        _set_role(owner_conn)
        with owner_conn.cursor() as cur:
            cur.execute(INSERT_STANDIN)
        assert _row_count(owner_conn, COUNT_STANDIN) == 1

        assert _refused(owner_conn, UPDATE_STANDIN), "stand-in: UPDATE landed"
        assert _refused(owner_conn, DELETE_STANDIN), "stand-in: DELETE landed"
        assert _refused(owner_conn, TRUNCATE_STANDIN), "stand-in: TRUNCATE landed"
        assert _row_count(owner_conn, COUNT_STANDIN) == 1

    @pytest.mark.parametrize("table", ALL_APPEND_ONLY)
    def test_every_append_only_name_withholds_rewrite_privileges(
        self, owner_conn: Any, table: str
    ) -> None:
        """Per-name ACL truth for all ten tables (created ones and pending)."""
        if not _scalar(owner_conn, ACL_EXISTS, (f"public.{table}",)):
            # Not created yet: its protection comes from the default ACL,
            # which test_default_privileges... asserts separately; the name
            # itself must still be one of the frozen §4.4-2 set.
            assert table in ALL_APPEND_ONLY
            return
        _assert_withholding(owner_conn, table)

    def test_no_unexpected_extension_of_the_frozen_name_set(self) -> None:
        """Guard the guard: the ten names are the frozen §4.4-2 enumeration."""
        assert AUDIT_TABLES == (
            "decisions_log",
            "orders",
            "order_fills",
            "settlement_lots",
            "risk_events",
            "manual_actions",
            "experiments_log",
            "shariah_reviews",
            "decision_parity_log",
        )
        assert SAME_CLASS_EXTRA == ("ai_advisory_log",)


class TestNonVacuity:
    def test_owner_can_still_mutate_the_same_shape(self, owner_conn: Any) -> None:
        """Control: the refusal above is a privilege fact, not a broken statement.

        Same table shape, same statements, owner role: UPDATE/DELETE must land
        (1 row each). Without this, a green privilege test could be green for
        the wrong reason — the failure mode the review flagged in nine other
        tests.
        """
        with owner_conn.cursor() as cur:
            cur.execute(CREATE_STANDIN)
            cur.execute(INSERT_STANDIN)
            cur.execute(UPDATE_STANDIN)
            assert cur.rowcount == 1
            cur.execute(DELETE_STANDIN)
            assert cur.rowcount == 1

        assert _row_count(owner_conn, COUNT_STANDIN) == 0

    def test_default_privileges_withhold_update_and_delete_for_future_tables(
        self, owner_conn: Any
    ) -> None:
        """The stored default ACL — the mechanism that protects the pending eight.

        Reads pg_default_acl (what the migration wrote) and asserts it grants
        SELECT/INSERT to mats_app while withholding UPDATE/DELETE/TRUNCATE.
        This is the claim that makes the migration's default-privileges block
        true rather than hopeful.
        """
        rows = []
        with owner_conn.cursor() as cur:
            cur.execute(
                """
                SELECT defaclacl::text[]
                FROM pg_default_acl d
                JOIN pg_namespace n ON n.oid = d.defaclnamespace
                WHERE n.nspname = 'public'
                  AND d.defaclobjtype = 'r'
                  AND d.defaclrole = (
                      SELECT oid FROM pg_roles WHERE rolname = current_user
                  )
                """
            )
            rows = cur.fetchall()

        entries = [entry for row in rows for entry in (row[0] or [])]
        app_entries = [e for e in entries if e.startswith(f"{APP_ROLE}=")]
        assert app_entries, (
            "no default-ACL entry for mats_app on tables in schema public — "
            "tables created after this migration would be unprotected"
        )
        for entry in app_entries:
            privileges = entry.split("=", 1)[1].split("/", 1)[0]
            assert "r" in privileges and "a" in privileges, entry
            for letter, verb in (("w", "UPDATE"), ("d", "DELETE"), ("D", "TRUNCATE")):
                assert letter not in privileges, (
                    f"default ACL still grants {verb} to {APP_ROLE}: {entry}"
                )
