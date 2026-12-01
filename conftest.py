"""Root conftest — sets environment variables before any shared module imports.

shared/config.py reads env vars at import time using environs.
These must be set BEFORE pytest discovers and imports test modules.
"""

import os

# Set all required env vars for testing BEFORE any shared module imports
os.environ.setdefault("SUPABASE_URL", "")
os.environ.setdefault("SUPABASE_SERVICE_KEY", "")
os.environ.setdefault("SUPABASE_ANON_KEY", "")
os.environ.setdefault("GOOGLE_AI_API_KEY_1", "test-key-1")
os.environ.setdefault("GOOGLE_AI_API_KEY_2", "test-key-2")
os.environ.setdefault("GOOGLE_AI_API_KEY_3", "test-key-3")
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-telegram-token")
os.environ.setdefault("MATS_API_KEY", "test-mats-api-key")
os.environ.setdefault("AGENT_HOST", "127.0.0.1")
os.environ.setdefault("RISK_AGENT_HOST", "risk_management")
