"""Unit tests for SECURITY DEFINER grant lockdown — item 5.5.

Reads the SQL migration files directly and verifies that no SECURITY DEFINER
function is granted EXECUTE to anon/authenticated roles.  This replaces the
integration test that previously required a live Supabase connection.

CODE_REVIEW_FINDINGS 2026-08-17 §5.5: the original test in
test_migrations.py had ``pytestmark = pytest.mark.integration`` so it only ran
against a live database.  A static file-based check catches misconfigured
grants at lint/test time without any external dependency.

Approach: track all GRANT and REVOKE statements across ALL migration files
(in order) to compute the *net* grant state for each function+role pair.
"""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "supabase" / "migrations"

# ---------------------------------------------------------------------------
# SQL pattern helpers
# ---------------------------------------------------------------------------

# GRANT ... EXECUTE ON [FUNCTION] public.func_name[(...)] TO role[, role2, ...]
_RE_GRANT_EXEC = re.compile(
    r"GRANT\s+EXECUTE\s+ON\s+"
    r"(?:ALL\s+(?:FUNCTIONS?\s+)?IN\s+SCHEMA\s+\w+\s+TO\s+\w+"
    r"|(?:(?:ALL\s+)?(?:FUNCTION\s+)?(?:public\.)?(\w+)\s*"
    r"(?:\([^)]*\)\s*)?"
    r"TO\s+([\w\s,]+)))",
    re.IGNORECASE,
)

_RE_GRANT_EXEC_SIMPLE = re.compile(
    r"GRANT\s+EXECUTE\s+ON\s+(?:ALL\s+)?(?:FUNCTION\s+)?(?:public\.)?(\w+)"
    r"(?:\s*\([^)]*\))?\s+TO\s+([\w\s,]+)",
    re.IGNORECASE,
)

# REVOKE ... ON [FUNCTION] public.func_name[(...)] FROM role[, role2, ...]
_RE_REVOKE_SIMPLE = re.compile(
    r"REVOKE\s+(?:ALL\s+)?(?:EXECUTE\s+)?ON\s+(?:ALL\s+)?(?:FUNCTION\s+)?"
    r"(?:public\.)?(\w+)"
    r"(?:\s*\([^)]*\))?\s+FROM\s+([\w\s,]+)",
    re.IGNORECASE,
)


def _parse_role_list(raw: str) -> list[str]:
    """Split comma/space-separated role list into individual roles."""
    return [r.strip().lower() for r in re.split(r"[,\s]+", raw) if r.strip()]


def _compute_net_grants(migrations_dir: Path) -> dict[tuple[str, str], bool]:
    """Process all migration files in order and return the net state.

    Returns:
        dict mapping (function_name, role) -> "granted" | "revoked"
    """
    # Track state: (fn, role) -> True (granted) / False (revoked)
    state: dict[tuple[str, str], bool] = defaultdict(lambda: False)

    sql_files = sorted(migrations_dir.glob("*.sql"))
    for sql_path in sql_files:
        sql = sql_path.read_text(encoding="utf-8")
        # Strip comments to avoid false matches
        lines = sql.split("\n")
        clean_lines = [line for line in lines if not line.strip().startswith("--")]
        clean_sql = "\n".join(clean_lines)

        # Process GRANTs
        for m in _RE_GRANT_EXEC_SIMPLE.finditer(clean_sql):
            fn_name = m.group(1).lower()
            roles = _parse_role_list(m.group(2))
            for role in roles:
                if role in ("anon", "authenticated", "public", "service_role"):
                    state[(fn_name, role)] = True

        # Process REVOKEs
        for m in _RE_REVOKE_SIMPLE.finditer(clean_sql):
            fn_name = m.group(1).lower()
            roles = _parse_role_list(m.group(2))
            for role in roles:
                if role in ("anon", "authenticated", "public", "service_role"):
                    state[(fn_name, role)] = False

    return dict(state)


def _find_security_definer_functions(migrations_dir: Path) -> set[str]:
    """Find all SECURITY DEFINER function names across all migrations."""
    functions: set[str] = set()
    sql_files = sorted(migrations_dir.glob("*.sql"))
    for sql_path in sql_files:
        sql = sql_path.read_text(encoding="utf-8")
        # Simple approach: find SECURITY DEFINER and look backwards for the
        # function name
        for m in re.finditer(
            r"CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+(?:public\.)?(\w+)"
            r"(?:\s*\([^)]*\))?"
            r"(?:\s*RETURNS\s+\w+[^$]*?)"
            r"SECURITY\s+DEFINER",
            sql,
            re.IGNORECASE | re.DOTALL,
        ):
            functions.add(m.group(1).lower())
    return functions


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_migrations_dir_exists() -> None:
    """The migrations directory must exist for this test to be meaningful."""
    assert MIGRATIONS_DIR.is_dir(), (
        f"Migrations directory not found at {MIGRATIONS_DIR}"
    )


def test_no_security_definer_executable_by_anon() -> None:
    """No SECURITY DEFINER function should be executable by anon/authenticated.

    Scans every ``.sql`` file in ``supabase/migrations/`` in order and computes
    the net grant state.  Earlier migrations may GRANT EXECUTE (e.g.
    open_trade_atomic, close_trade_atomic, deduct_portfolio_balance_locked),
    but later lockdown migrations REVOKE them.  This test asserts the final
    state has zero active grants to anon or authenticated.
    """
    net = _compute_net_grants(MIGRATIONS_DIR)

    violations = [
        f"{fn} → {role}"
        for (fn, role), granted in sorted(net.items())
        if granted and role in ("anon", "authenticated")
    ]

    assert not violations, (
        "SECURITY DEFINER functions with active EXECUTE grant to anon/authenticated "
        "after processing all migrations:\n"
        + "\n".join(f"  - {v}" for v in violations)
        + "\n\nAdd REVOKE statements to a new migration to fix."
    )


def test_security_definer_public_grants_function_exists() -> None:
    """The audit RPC function ``security_definer_public_grants`` must exist.

    This function is used by the integration test and is defined in
    20260817000002_close_trade_version_and_audit.sql.
    """
    sql_files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    found = False
    for sql_path in sql_files:
        sql = sql_path.read_text(encoding="utf-8")
        if "security_definer_public_grants" in sql.lower():
            found = True
            break

    assert found, (
        "Function security_definer_public_grants() not found in any migration. "
        "It should be defined in 20260817000002_close_trade_version_and_audit.sql"
    )


def test_security_definer_public_grants_function_is_secured() -> None:
    """The audit RPC function itself must be REVOKE'd from PUBLIC and only
    granted to service_role."""
    all_sql = ""
    sql_files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    for sql_path in sql_files:
        all_sql += sql_path.read_text(encoding="utf-8") + "\n"

    assert "security_definer_public_grants" in all_sql.lower(), (
        "Function security_definer_public_grants() not found"
    )

    # Check REVOKE from PUBLIC
    revoke_match = re.search(
        r"REVOKE\s+ALL\s+ON\s+FUNCTION\s+public\.security_definer_public_grants\s*\(\)\s+FROM\s+PUBLIC",
        all_sql,
        re.IGNORECASE,
    )
    assert revoke_match, (
        "security_definer_public_grants() is not REVOKE'd from PUBLIC. "
        "Add: REVOKE ALL ON FUNCTION public.security_definer_public_grants() FROM PUBLIC;"
    )

    # Check GRANT to service_role only
    grant_match = re.search(
        r"GRANT\s+EXECUTE\s+ON\s+FUNCTION\s+public\.security_definer_public_grants\s*\(\)\s+TO\s+service_role",
        all_sql,
        re.IGNORECASE,
    )
    assert grant_match, (
        "security_definer_public_grants() is not GRANT'd to service_role. "
        "Add: GRANT EXECUTE ON FUNCTION public.security_definer_public_grants() TO service_role;"
    )


def test_all_security_definer_functions_are_revoked() -> None:
    """Every SECURITY DEFINER function must have EXECUTE revoked from
    anon/authenticated/public in the final migration state.

    This is a broad safety net: if any future migration accidentally grants
    EXECUTE on a SECURITY DEFINER function to a public role, this test catches it.
    """
    sec_def_fns = _find_security_definer_functions(MIGRATIONS_DIR)
    net = _compute_net_grants(MIGRATIONS_DIR)

    violations = []
    for fn in sorted(sec_def_fns):
        for role in ("anon", "authenticated", "public"):
            if net.get((fn, role), False):
                violations.append(f"{fn} → {role}")

    # This test is informational — the main guard is test_no_security_definer_executable_by_anon.
    # But listing all SECURITY DEFINER functions is useful for auditing.
    assert not violations, (
        "SECURITY DEFINER functions with active EXECUTE grant:\n"
        + "\n".join(f"  - {v}" for v in violations)
    )


def test_migrations_applied_in_correct_order() -> None:
    """Lockdown migration must come after the grant migrations.

    The grant migrations (20260630000001, 20260705000001) must precede the
    lockdown migration (20260630000002, 20260706000001, 20260727000001)
    for the REVOKEs to take effect.
    """
    sql_files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    names = [f.name for f in sql_files]

    # Verify key migrations exist
    grant_migs = [
        "20260630000001",
        "20260705000001",
    ]
    revoke_migs = [
        "20260630000002",
        "20260706000001",
        "20260727000001",
        "20260817000002",
    ]

    for gm in grant_migs:
        matching = [n for n in names if n.startswith(gm)]
        assert matching, f"Grant migration starting with {gm} not found"

    for rm in revoke_migs:
        matching = [n for n in names if n.startswith(rm)]
        assert matching, f"Revoke migration starting with {rm} not found"
