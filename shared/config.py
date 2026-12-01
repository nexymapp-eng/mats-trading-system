"""Shared configuration module for MATS.

Validates and loads all environment variables using environs.
Raises EnvError on missing required variables (Constitution Principle IV).
"""

from __future__ import annotations

from pathlib import Path

from environs import Env

# ---------------------------------------------------------------------------
# Read .env from the repository root (two levels up from this file)
# ---------------------------------------------------------------------------
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
env = Env()
env.read_env(str(_PROJECT_ROOT / ".env"), override=False)

# ---------------------------------------------------------------------------
# Required variables — missing any of these raises EnvError immediately
# ---------------------------------------------------------------------------

# Supabase
SUPABASE_URL: str = env.str("SUPABASE_URL")
SUPABASE_SERVICE_KEY: str = env.str("SUPABASE_SERVICE_KEY")
SUPABASE_ANON_KEY: str = env.str("SUPABASE_ANON_KEY")

# Google AI Studio — 3 keys for rate limit rotation
# (3 keys x 1500 req/day = 4500 total capacity)
GOOGLE_AI_API_KEY_1: str = env.str("GOOGLE_AI_API_KEY_1")
GOOGLE_AI_API_KEY_2: str = env.str("GOOGLE_AI_API_KEY_2")
GOOGLE_AI_API_KEY_3: str = env.str("GOOGLE_AI_API_KEY_3")

# Convenience list for round-robin rotation in ai_client.py
GOOGLE_AI_API_KEYS: list[str] = [
    GOOGLE_AI_API_KEY_1,
    GOOGLE_AI_API_KEY_2,
    GOOGLE_AI_API_KEY_3,
]

# Telegram
TELEGRAM_BOT_TOKEN: str = env.str("TELEGRAM_BOT_TOKEN")

# ---------------------------------------------------------------------------
# Optional variables — default to safe values when absent
# ---------------------------------------------------------------------------

# Max requests per key per day (safety margin below the 1500 hard limit)
GOOGLE_AI_KEY_DAILY_LIMIT: int = env.int("GOOGLE_AI_KEY_DAILY_LIMIT", 1400)

# Telegram chat ID for sending notifications
TELEGRAM_CHAT_ID: str | None = env.str("TELEGRAM_CHAT_ID", None)

# ---------------------------------------------------------------------------
# Gulf stocks data sources
# ---------------------------------------------------------------------------
# Marketaux — PRIMARY for Gulf stocks (news + sentiment + OHLCV)
MARKETAUX_API_KEY: str | None = env.str("MARKETAUX_API_KEY", None)

# SAHMK — FALLBACK for Gulf stocks (price data only, optional)
SAHMK_API_KEY: str | None = env.str("SAHMK_API_KEY", None)

# ---------------------------------------------------------------------------
# Agent port assignments (for inter-agent communication)
# ---------------------------------------------------------------------------
ORCHESTRATOR_PORT: int = env.int("ORCHESTRATOR_PORT", 8000)
SHARIAH_PORT: int = env.int("SHARIAH_PORT", 8001)
TECHNICAL_PORT: int = env.int("TECHNICAL_PORT", 8002)
NEWS_PORT: int = env.int("NEWS_PORT", 8003)
# SENTIMENT_PORT removed — it duplicated NEWS_PORT (8003) and was never
# used anywhere; keeping two names for the same port was a dead-config trap.
MONITORING_PORT: int = env.int("MONITORING_PORT", 8004)
RISK_PORT: int = env.int("RISK_PORT", 8005)
BROKER_PORT: int = env.int("BROKER_PORT", 8006)

# ---------------------------------------------------------------------------
# Execution mode defaults
# ---------------------------------------------------------------------------
EXECUTION_MODE: str = env.str("EXECUTION_MODE", "paper").lower()

# ---------------------------------------------------------------------------
# IBKR Gateway (IBeam) connectivity — SESSION 17 (F12-1)
# ---------------------------------------------------------------------------
# The voyz/ibeam image runs the IBKR Client Portal Gateway which serves
# HTTPS on port 5000 with an auto-generated SELF-SIGNED certificate by
# default (IBeam docs: "curl -X GET https://localhost:5000/... -k").
# http:// must NEVER be used against it — the old http:// default was the
# F12-1 defect.
IBKR_GATEWAY_URL: str = env.str("IBKR_GATEWAY_URL", "https://ibkr_gateway:5000")
# TLS verification is SECURE BY DEFAULT. Two supported modes:
#   1. Production (recommended): provide proprietary certificates through the
#      IBeam Inputs Directory and point IBKR_GATEWAY_CA_BUNDLE at the cacert.pem
#      so the client fully verifies the gateway (trust + hostname).
#   2. Development only: set IBKR_GATEWAY_VERIFY_SSL=0 to skip verification.
#      This disables verification ONLY for the IBKR gateway client — it is
#      never a global insecure mode.
IBKR_GATEWAY_VERIFY_SSL: bool = env.bool("IBKR_GATEWAY_VERIFY_SSL", True)
IBKR_GATEWAY_CA_BUNDLE: str | None = env.str("IBKR_GATEWAY_CA_BUNDLE", None)

# ---------------------------------------------------------------------------
# Paper trading defaults
# ---------------------------------------------------------------------------
INITIAL_CAPITAL: float = env.float("INITIAL_CAPITAL", 1_000.00)
PAPER_TRADING_MODE: bool = env.bool("PAPER_TRADING_MODE", True)

# ---------------------------------------------------------------------------
# Agent communication settings (Constitution Principle IV — Fail Safe)
# ---------------------------------------------------------------------------
AGENT_CALL_TIMEOUT_SECONDS: int = env.int("AGENT_CALL_TIMEOUT_SECONDS", 30)
AGENT_RETRY_COUNT: int = env.int(
    "AGENT_RETRY_COUNT", 0
)  # No retry — fail safe, not retry-loop
AGENT_HEALTH_CHECK_INTERVAL_SECONDS: int = env.int(
    "AGENT_HEALTH_CHECK_INTERVAL_SECONDS", 60
)

AGENT_HOST: str = env.str("AGENT_HOST", "127.0.0.1")
ORCHESTRATOR_HOST: str = env.str("ORCHESTRATOR_HOST", AGENT_HOST)
RISK_AGENT_HOST: str = env.str("RISK_AGENT_HOST", AGENT_HOST)
SHARIAH_AGENT_HOST: str = env.str("SHARIAH_AGENT_HOST", AGENT_HOST)
TECHNICAL_AGENT_HOST: str = env.str("TECHNICAL_AGENT_HOST", AGENT_HOST)
NEWS_AGENT_HOST: str = env.str("NEWS_AGENT_HOST", AGENT_HOST)
BROKER_AGENT_HOST: str = env.str("BROKER_AGENT_HOST", AGENT_HOST)

# Data fetch timeout (Binance / yfinance OHLCV requests)
DATA_TIMEOUT_SECONDS: int = 30

# Gemma AI API timeout (used only for Gemma API calls, not agent-to-agent communication)
GEMMA_TIMEOUT_SECONDS: int = 90

# ---------------------------------------------------------------------------
# API Authentication (FR-031)
# ---------------------------------------------------------------------------
# Bootstrap API key — allows initial setup before Supabase has entries.
# Set to None to require all auth through Supabase api_keys table.
MATS_API_KEY: str | None = env.str("MATS_API_KEY", None)

# Deployment environment: "development" (default) or "production".
# In production the bootstrap key MUST be a real, strong secret — startup
# fails closed otherwise (F20-3).
MATS_ENV: str = env.str("MATS_ENV", "development").lower()

# Values that must never be used as a real API key. Matching is
# case-insensitive; a production key containing one of these as the whole
# value (or the "your-" placeholder family) is rejected.
_API_KEY_PLACEHOLDERS = frozenset(
    {
        "your-mats-api-key",
        "your-api-key",
        "your-secret-key",
        "changeme",
        "change-me",
        "placeholder",
        "example",
        "dummy",
        "secret",
        "password",
        "admin",
        "test",
        "default",
    }
)
_API_KEY_MIN_LENGTH = 24


def validate_bootstrap_api_key(key: str | None, deployment_env: str) -> None:
    """Validate the bootstrap MATS_API_KEY (F20-3).

    Raises environs' EnvError when ``deployment_env`` is "production" and the
    key is missing, a known placeholder/default, or too weak. In non-production
    environments only a loud warning is emitted so local development keeps
    working while production startup fails closed.
    """
    from environs import EnvError

    problems: list[str] = []
    if key is None or not key.strip():
        problems.append("MATS_API_KEY is missing/empty")
    else:
        k = key.strip()
        if k.lower() in _API_KEY_PLACEHOLDERS:
            problems.append(f"MATS_API_KEY is a known placeholder value ({k!r})")
        elif k.lower().startswith("your-") or k.lower().endswith("-here"):
            problems.append(f"MATS_API_KEY looks like a placeholder ({k!r})")
        elif len(k) < _API_KEY_MIN_LENGTH:
            problems.append(
                f"MATS_API_KEY is too weak ({len(k)} chars; minimum {_API_KEY_MIN_LENGTH})"
            )

    if not problems:
        return

    if deployment_env == "production":
        raise EnvError(
            "STARTUP REFUSED (fail-closed): invalid production API key — "
            + "; ".join(problems)
            + ". Set a strong MATS_API_KEY (>=24 random chars) before deploying."
        )
    logger_config_warning = (
        "DEVELOPMENT WARNING: " + "; ".join(problems) + " — "
        "this would hard-fail in MATS_ENV=production (F20-3)."
    )
    import logging as _logging

    _logging.getLogger(__name__).warning(logger_config_warning)


validate_bootstrap_api_key(MATS_API_KEY, MATS_ENV)

# Optional pepper for API-key hashing (HMAC-SHA256). When empty, keys are
# hashed with plain SHA-256 for backward compatibility with keys already
# stored in the api_keys table. Set this in production to salt new keys.
AUTH_KEY_PEPPER: str = env.str("AUTH_KEY_PEPPER", "")

# In-memory rate limiting for failed authentication attempts, keyed by
# client IP. Protects the Supabase api_keys lookup from brute-force probes.
AUTH_RATE_LIMIT_MAX_ATTEMPTS: int = env.int("AUTH_RATE_LIMIT_MAX_ATTEMPTS", 10)
AUTH_RATE_LIMIT_WINDOW_SECONDS: int = env.int("AUTH_RATE_LIMIT_WINDOW_SECONDS", 300)

# ---------------------------------------------------------------------------
# Data Retention (FR-032)
# ---------------------------------------------------------------------------
# Single unified retention window for ALL operational tables.
# Open trades (and every row linked to them) are never deleted.
RETENTION_DAYS: int = env.int("RETENTION_DAYS", 7)

# Safety cap on day-sized delete batches per table per run, so a table with
# years of backlog cannot monopolise the nightly job.
RETENTION_MAX_BATCHES: int = env.int("RETENTION_MAX_BATCHES", 400)

# SM12 (Session 11): cancelled trades keep closed_at = NULL forever, so the
# closed_at window can never age them out — they are cleaned by opened_at.
CANCELLED_TRADES_RETENTION_DAYS: int = env.int("CANCELLED_TRADES_RETENTION_DAYS", 90)

# SM12 (Session 11): security_audit_log holds RLS policy-change evidence;
# its retention floor is 90 days regardless of RETENTION_DAYS.
SECURITY_AUDIT_RETENTION_DAYS: int = env.int("SECURITY_AUDIT_RETENTION_DAYS", 90)

# Deprecated per-table windows — superseded by RETENTION_DAYS.
# Kept only so existing .env files and imports do not break.
LOG_RETENTION_DAYS: int = env.int("LOG_RETENTION_DAYS", RETENTION_DAYS)
CACHE_RETENTION_DAYS: int = env.int("CACHE_RETENTION_DAYS", RETENTION_DAYS)
STATUS_HISTORY_RETENTION_DAYS: int = env.int(
    "STATUS_HISTORY_RETENTION_DAYS", RETENTION_DAYS
)
OHLCV_RETENTION_DAYS: int = env.int("OHLCV_RETENTION_DAYS", RETENTION_DAYS)

# ---------------------------------------------------------------------------
# Monitoring agent settings
# ---------------------------------------------------------------------------
HEALTH_CHECK_INTERVAL_SECONDS: int = env.int("HEALTH_CHECK_INTERVAL_SECONDS", 60)
HEALTH_CHECK_TIMEOUT_SECONDS: int = env.int("HEALTH_CHECK_TIMEOUT_SECONDS", 30)
DEGRADED_THRESHOLD_SECONDS: float = env.float("DEGRADED_THRESHOLD_SECONDS", 5.0)
METRICS_SCHEDULE_HOUR: int = env.int("METRICS_SCHEDULE_HOUR", 0)
