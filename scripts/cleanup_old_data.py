"""Manual entry point for the MATS data retention policy.

The policy itself lives in agents/orchestrator/retention.py and runs
automatically every night at 03:00 UTC. This script only exists for on-demand
runs and inspection:

    python scripts/cleanup_old_data.py --dry-run
    python scripts/cleanup_old_data.py
"""

from __future__ import annotations

import argparse
import sys

sys.path.insert(0, ".")

from agents.orchestrator.retention import (
    RETENTION_DAYS,
    run_data_retention_sync,
)


def run_cleanup(dry_run: bool = False) -> dict[str, int]:
    """Run the unified retention policy and print a summary.

    Args:
        dry_run: When True, only report eligible row counts.

    Returns:
        Dict mapping table name to rows deleted (or eligible, in dry-run).
    """
    print("=" * 72)
    print(f"MATS DATA RETENTION | window={RETENTION_DAYS} days | dry_run={dry_run}")
    print("Open trades and their linked records are always preserved.")
    print("=" * 72)

    results = run_data_retention_sync(dry_run=dry_run)

    action = "Eligible" if dry_run else "Deleted"
    for table, count in results.items():
        value = "FAILED" if count == -1 else f"{count:8d}"
        print(f"  {table:24s}: {action} {value}")
    print("=" * 72)

    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="MATS data retention cleanup")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Only count rows that would be deleted, without deleting them",
    )
    args = parser.parse_args()

    run_cleanup(dry_run=args.dry_run)


if __name__ == "__main__":
    main()
