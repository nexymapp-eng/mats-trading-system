"""Reddit API verification script for MATS.

Tests PRAW connection by reading a post from r/cryptocurrency.
Run: uv run python scripts/test_reddit.py

Phase 0 Checkpoint: OPTIONAL — system works without Reddit data.
"""

from __future__ import annotations

import sys


def main() -> None:
    """Test Reddit API connectivity via PRAW."""
    try:
        from shared.config import REDDIT_CLIENT_ID, REDDIT_CLIENT_SECRET
    except Exception as e:
        print(f"❌ Config import failed: {e}")
        sys.exit(1)

    print("=" * 50)
    print("MATS — Reddit API Connection Test")
    print("=" * 50)
    print()

    if not REDDIT_CLIENT_ID or not REDDIT_CLIENT_SECRET:
        print(
            "⚠️  Reddit credentials not configured (REDDIT_CLIENT_ID / REDDIT_CLIENT_SECRET)"
        )
        print("   This is OPTIONAL — the News & Sentiment agent will use")
        print("   RSS, Binance News, and Yahoo Finance sources instead.")
        print()
        print("✅ Graceful skip — Reddit is optional")
        sys.exit(0)

    if REDDIT_CLIENT_ID.startswith("your-") or REDDIT_CLIENT_SECRET.startswith("your-"):
        print("⚠️  Reddit credentials are still placeholders — skipping")
        print("   Update .env with real credentials from reddit.com/prefs/apps")
        print()
        print("✅ Graceful skip — Reddit is optional")
        sys.exit(0)

    import praw

    try:
        reddit = praw.Reddit(
            client_id=REDDIT_CLIENT_ID,
            client_secret=REDDIT_CLIENT_SECRET,
            user_agent="MATS:v0.1.0 (by /u/mats_bot)",
        )

        subreddit = reddit.subreddit("cryptocurrency")
        post = next(iter(subreddit.hot(limit=1)))
        print("📰 Latest post from r/cryptocurrency:")
        print(f"   Title: {post.title[:80]}")
        print(f"   Score: {post.score}")
        print()
        print("✅ Reddit connection test PASSED")
    except Exception as e:
        print(f"❌ Reddit connection failed: {e}")
        print("   Check REDDIT_CLIENT_ID and REDDIT_CLIENT_SECRET in .env")
        print("   This is optional — system works without Reddit data")
        sys.exit(1)


if __name__ == "__main__":
    main()
