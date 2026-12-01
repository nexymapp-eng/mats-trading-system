"""Telegram bot verification script for MATS.

Tests that the Telegram bot can send a message.
Run: uv run python scripts/test_telegram.py

Phase 0 Checkpoint: Recommended — catches bot misconfiguration early.
"""

from __future__ import annotations

import asyncio
import sys

try:
    from shared.config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
except Exception as e:
    print(f"❌ Config import failed: {e}")
    sys.exit(1)


async def send_test_message() -> bool:
    """Send a test message via Telegram bot."""
    from telegram import Bot

    if not TELEGRAM_CHAT_ID:
        print("⚠️  TELEGRAM_CHAT_ID is not set.")
        print("   To find your chat ID:")
        print("   1. Send any message to your bot")
        print(
            f"   2. Open: https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/getUpdates"
        )
        print("   3. Find 'chat' → 'id' in the JSON response")
        print("   4. Add TELEGRAM_CHAT_ID=<your-id> to .env")
        return False

    bot = Bot(token=TELEGRAM_BOT_TOKEN)
    message = await bot.send_message(
        chat_id=TELEGRAM_CHAT_ID,
        text="✅ MATS Telegram Bot Test\n\nIf you see this, your bot is configured correctly!",
    )
    print(f"   📤 Message sent (ID: {message.message_id})")
    return True


def main() -> None:
    """Test Telegram bot connectivity."""
    print("=" * 50)
    print("MATS — Telegram Bot Connection Test")
    print("=" * 50)
    print()

    if TELEGRAM_BOT_TOKEN.startswith("your-") or not TELEGRAM_BOT_TOKEN:
        print("⚠️  TELEGRAM_BOT_TOKEN is a placeholder")
        print("   Create a bot via @BotFather on Telegram and update .env")
        sys.exit(1)

    print("🤖 Testing bot token...")

    try:
        result = asyncio.run(send_test_message())
        if result:
            print()
            print("✅ Telegram bot test PASSED")
        else:
            print()
            print("⚠️  Bot token is valid but CHAT_ID is missing")
            print("   Follow the instructions above to get your chat ID")
            sys.exit(1)
    except Exception as e:
        print(f"❌ Telegram test failed: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
