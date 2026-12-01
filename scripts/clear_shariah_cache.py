"""Clear stale 'unclassified' shariah classifications from Supabase.

Run once after deploying the classifier fix so that previously-blocked
symbols get re-classified on their next scan cycle.
"""

import sys

sys.path.insert(0, ".")

from shared.supabase_client import get_supabase_client


def main():
    client = get_supabase_client()

    # Delete all 'unclassified' entries — they'll be re-classified with the new code
    result = (
        client.table("shariah_classifications")
        .delete()
        .eq("status", "unclassified")
        .execute()
    )
    deleted = len(result.data) if result.data else 0
    print(
        f"Deleted {deleted} stale 'unclassified' entries from shariah_classifications"
    )

    # Show remaining classifications
    remaining = (
        client.table("shariah_classifications")
        .select("symbol,status,classification_method,created_at")
        .order("created_at", desc=True)
        .limit(20)
        .execute()
    )
    if remaining.data:
        print("\nRemaining classifications:")
        for r in remaining.data:
            print(
                f"  {r['symbol']:12s} → {r['status']:12s} ({r['classification_method']})"
            )
    else:
        print("\nNo remaining classifications (cache is empty)")


if __name__ == "__main__":
    main()
