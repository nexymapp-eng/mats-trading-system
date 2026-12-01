"""Gemini AI client with multi-key rotation for MATS.

Wraps the google-generativeai SDK with round-robin key rotation
to maximize free-tier rate limits (3 keys x 1500 req/day = 4500 total).

The underlying model is Gemma 4 31B (``GEMMA_MODEL_NAME``), served via the
Google Gemini API — hence the ``Gemini*`` error classes.

Rotation strategy:
- Select key with lowest current usage
- Rotate to next key when current key reaches DAILY_LIMIT - 100 (1400)
- Reset all counters at midnight UTC
- Raise AllKeysExhaustedError when all keys exceed daily limit
"""

from __future__ import annotations

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime

from google import genai

from shared.config import (
    GEMMA_TIMEOUT_SECONDS,
    GOOGLE_AI_API_KEYS,
    GOOGLE_AI_KEY_DAILY_LIMIT,
)
from shared.logger import submit_db_write

logger = logging.getLogger(__name__)
GEMMA_MODEL_NAME = "gemma-4-31b-it"

# Shared executor reused across every AI request — creating a fresh
# ThreadPoolExecutor per call added ~ms of overhead and churned threads.
_AI_EXECUTOR = ThreadPoolExecutor(
    max_workers=4,
    thread_name_prefix="mats-ai",
)


class AllKeysExhaustedError(Exception):
    """All Google AI API keys have reached their daily limit."""


class GeminiRateLimitError(Exception):
    """Gemini API quota or rate limit was exhausted."""


class GeminiTimeoutError(Exception):
    """Request to the Gemini API timed out."""


class GeminiServiceUnavailableError(Exception):
    """Gemini API returned 503 UNAVAILABLE on every available key."""


class GeminiClient:
    """AI client with multi-key rotation for Google Gemini.

    Tracks per-key daily usage and rotates to the key with lowest
    usage. Resets counters at midnight UTC.
    """

    def __init__(self) -> None:
        self._key_usage: dict[str, int] = {key: 0 for key in GOOGLE_AI_API_KEYS}
        self._last_reset_date: date = datetime.now(tz=UTC).date()

    def _maybe_reset_counters(self) -> None:
        """Reset daily usage counters if a new day has started (UTC)."""
        today = datetime.now(tz=UTC).date()
        if today > self._last_reset_date:
            for key in self._key_usage:
                self._key_usage[key] = 0
            self._last_reset_date = today
            logger.info("AI client daily counters reset for %s", today)

    def _select_key(self) -> str:
        """Select the API key with the lowest current daily usage.

        Returns:
            The API key string to use.

        Raises:
            AllKeysExhaustedError: If all keys have exceeded the daily limit.
        """
        self._maybe_reset_counters()

        # Find key with lowest usage
        best_key: str | None = None
        best_usage: int = GOOGLE_AI_KEY_DAILY_LIMIT + 1

        for key, usage in self._key_usage.items():
            if usage < best_usage:
                best_key = key
                best_usage = usage

        if best_key is None or best_usage >= GOOGLE_AI_KEY_DAILY_LIMIT:
            msg = (
                f"All {len(GOOGLE_AI_API_KEYS)} Google AI keys have reached "
                f"the daily limit of {GOOGLE_AI_KEY_DAILY_LIMIT} requests."
            )
            raise AllKeysExhaustedError(msg)

        return best_key

    def generate_content(
        self,
        prompt: str,
        system_prompt: str = "",
        temperature: float = 0.7,
        max_tokens: int = 2048,
    ) -> str:
        """Generate content using Gemma 4 31b (via Gemini API) with key rotation.

        Automatically selects the key with lowest daily usage.
        Rotates to next key when current key approaches daily limit.

        Args:
            prompt: User prompt.
            system_prompt: System instruction (optional).
            temperature: Sampling temperature (default: 0.7).
            max_tokens: Max response tokens (default: 2048).

        Returns:
            Generated text content.

        Raises:
            AllKeysExhaustedError: All keys have reached daily limit.
            GeminiTimeoutError: Request exceeded GEMMA_TIMEOUT_SECONDS.
            GeminiServiceUnavailableError: API 503 on every key.
        """
        saw_timeout = False
        last_503_key: str | None = None
        saw_rate_limit = False

        for _retry in range(len(GOOGLE_AI_API_KEYS)):
            key = self._select_key()

            def _call_api(
                model_name: str = GEMMA_MODEL_NAME,
                api_key: str = key,
            ) -> str:
                client = genai.Client(api_key=api_key)
                from typing import Any

                contents: list[dict[str, Any]] = []
                if system_prompt:
                    contents.append(
                        {"role": "user", "parts": [{"text": system_prompt}]}
                    )
                    contents.append(
                        {"role": "model", "parts": [{"text": "Understood."}]}
                    )
                contents.append({"role": "user", "parts": [{"text": prompt}]})

                response = client.models.generate_content(  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
                    model=model_name,
                    # google-genai 1.72.0 stubs reject the dict shape the runtime accepts
                    contents=contents,  # pyright: ignore[reportArgumentType]
                    config=genai.types.GenerateContentConfig(
                        temperature=temperature,
                        max_output_tokens=max_tokens,
                    ),
                )
                if response is None:
                    raise RuntimeError(f"{model_name} API returned None response")
                return response.text or ""

            models_to_try = [GEMMA_MODEL_NAME]
            for model_name in models_to_try:
                try:
                    future = _AI_EXECUTOR.submit(_call_api, model_name)
                    result = future.result(timeout=GEMMA_TIMEOUT_SECONDS)

                    # Track usage
                    self._key_usage[key] += 1
                    logger.debug(
                        "AI request completed. Key usage: %s/%s",
                        self._key_usage[key],
                        GOOGLE_AI_KEY_DAILY_LIMIT,
                    )

                    # Log to Supabase for global tracking (fire-and-forget so a
                    # slow DB write never delays the AI response). Key/model are
                    # bound as defaults so the closure snapshots this attempt.
                    def _log_ai_call_to_db(
                        key: str = key,
                        model_name: str = model_name,
                    ) -> None:
                        try:
                            from shared.supabase_client import get_supabase_client

                            client = get_supabase_client()
                            client.table("app_logs").insert(
                                {
                                    "agent_name": "ai_client",
                                    "level": "INFO",
                                    "message": "AI generation completed",
                                    "context": {
                                        "ai_call": True,
                                        "key_suffix": key[-4:] if key else None,
                                        "model": model_name,
                                    },
                                }
                            ).execute()
                        except Exception as db_err:
                            logger.error(
                                "Failed to log AI call to Supabase: %s", db_err
                            )

                    submit_db_write(_log_ai_call_to_db)

                    return result

                except TimeoutError:
                    saw_timeout = True
                    logger.warning(
                        "%s API request timed out after %s seconds",
                        model_name,
                        GEMMA_TIMEOUT_SECONDS,
                    )
                    continue
                except Exception as exc:
                    exc_str = str(exc)
                    if "429" in exc_str or "RESOURCE_EXHAUSTED" in exc_str:
                        logger.warning(
                            "Key hit rate limit (429). Rotating to next key."
                        )
                        self._key_usage[key] = GOOGLE_AI_KEY_DAILY_LIMIT
                        saw_rate_limit = True
                        break  # Break model loop to rotate key
                    if "503" in exc_str or "UNAVAILABLE" in exc_str:
                        logger.warning(
                            "Gemini API is temporarily overloaded (503). Retrying with another key."
                        )
                        last_503_key = key
                        break  # Break model loop to rotate key
                    if "500" in exc_str or "INTERNAL" in exc_str:
                        logger.warning(
                            f"Internal error with {model_name} (500). Retrying next model."
                        )
                        continue  # Try next model

                    logger.error("Gemini API error with %s: %s", model_name, exc)
                    continue  # Try next model or fail

            # If we exhausted models without returning and didn't break for key rotation,
            # we should continue to next key. Wait, if we didn't break, the loop finishes.
            continue

        if last_503_key is not None and not saw_rate_limit:
            msg = (
                f"All API keys returned 503 UNAVAILABLE. "
                f"Last 503 from key ending ...{last_503_key[-4:]}. "
                f"This is likely a transient outage — retry later."
            )
            raise GeminiServiceUnavailableError(msg)

        if saw_timeout:
            raise GeminiTimeoutError(
                f"AI request timed out after {GEMMA_TIMEOUT_SECONDS} seconds"
            )

        raise GeminiRateLimitError("All API keys failed or exceeded quota")


# ---------------------------------------------------------------------------
# Module-level convenience function
# ---------------------------------------------------------------------------

_client: GeminiClient | None = None


async def generate(prompt: str, system_prompt: str = "") -> str:
    """Async convenience wrapper around GeminiClient.generate_content.

    Creates a singleton client on first call. Used by agents that need
    a simple one-liner AI call without managing client lifecycle.

    The synchronous call runs in a worker thread so the event loop is never
    blocked while the Gemini API request is in flight.

    Args:
        prompt: User prompt.
        system_prompt: Optional system instruction.

    Returns:
        Generated text content.
    """
    global _client
    if _client is None:
        _client = GeminiClient()
    return await asyncio.to_thread(
        _client.generate_content,
        prompt,
        system_prompt=system_prompt,
    )
