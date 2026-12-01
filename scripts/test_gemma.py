"""Gemma API verification script for MATS.

Tests each Google AI Studio API key by sending a simple prompt.
Run: uv run python scripts/test_gemma.py

Phase 0 checkpoint: this script is for manual verification, not pytest.
"""

from __future__ import annotations

import sys

from google import genai

__test__ = False


def check_key(key_index: int, api_key: str) -> bool:
    """Test a single API key by sending a simple prompt to Gemma."""
    print(f"\nTesting key {key_index + 1}...")

    if api_key.startswith("your-key") or not api_key:
        print(f"   Key {key_index + 1} is a placeholder - skipping")
        return False

    try:
        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model="gemma-4-31b-it",
            contents="Reply with exactly: MATS_TEST_OK",
            config=genai.types.GenerateContentConfig(
                max_output_tokens=20,
                temperature=0.0,
            ),
        )
        text = response.text.strip() if response.text else ""
        print(f"   Response: {text[:100]}")
        print(f"   Key {key_index + 1} works")
        return True
    except Exception as exc:
        print(f"   Key {key_index + 1} failed: {exc}")
        return False


def main() -> None:
    """Test all Gemma API keys."""
    try:
        from shared.config import GOOGLE_AI_API_KEYS
    except Exception as exc:
        print(f"Failed to load API keys from shared.config: {exc}")
        sys.exit(1)

    print("=" * 50)
    print("MATS - Gemma API Connection Test")
    print("=" * 50)

    results: list[bool] = []
    for index, key in enumerate(GOOGLE_AI_API_KEYS):
        results.append(check_key(index, key))

    print("\n" + "=" * 50)
    passed = sum(results)
    total = len(results)
    print(f"Results: {passed}/{total} keys passed")

    if passed == 0:
        print("No keys work - update .env with real API keys")
        sys.exit(1)
    if passed < total:
        print(f"{total - passed} key(s) failed - check .env values")
        print("System can still work with reduced capacity")
        return

    print("All Gemma API keys verified")


if __name__ == "__main__":
    main()
