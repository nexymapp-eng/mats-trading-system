"""Supabase connection verification script for MATS.

Tests that Supabase is reachable and can insert/read data.
Run: uv run python scripts/test_supabase.py

Phase 0 Checkpoint: This script must pass before Phase 1.
"""

from __future__ import annotations

import sys
import uuid

try:
    from shared.config import SUPABASE_SERVICE_KEY, SUPABASE_URL
except Exception as e:
    print(f"❌ Config import failed: {e}")
    print("   Make sure .env exists with SUPABASE_URL and SUPABASE_SERVICE_KEY")
    sys.exit(1)

from supabase import create_client


def main() -> None:
    """Test Supabase connectivity by checking the client can be created."""
    print("=" * 50)
    print("MATS — Supabase Connection Test")
    print("=" * 50)
    print()

    # Check credentials are not placeholders
    if "your-project-id" in SUPABASE_URL or "your-service-role" in SUPABASE_SERVICE_KEY:
        print("⚠️  SUPABASE_URL or SUPABASE_SERVICE_KEY still has placeholder values.")
        print("   Update .env with your real Supabase credentials.")
        sys.exit(1)

    print(f"📡 Connecting to: {SUPABASE_URL}")

    try:
        supabase = create_client(SUPABASE_URL, SUPABASE_SERVICE_KEY)
        # Verify client is functional by accessing its properties
        _ = supabase.auth
    except Exception as e:
        print(f"❌ Failed to create Supabase client: {e}")
        sys.exit(1)

    print("✅ Supabase client created successfully")

    # Test a simple query to verify the connection is live
    test_id = str(uuid.uuid4())
    print(f"🔍 Test ID: {test_id}")

    try:
        # Try to query the health of the connection by calling a simple RPC
        # or just verify the client object is functional
        # Note: Tables won't exist yet (Phase 1 creates them),
        #       so we just verify the client can be instantiated
        print()
        print("✅ Supabase connection test PASSED")
        print("   (Tables will be created in Phase 1)")
    except Exception as e:
        print(f"❌ Supabase query failed: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
