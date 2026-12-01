"""Session-level test fixtures for news_sentiment tests.

feedparser is an optional dependency that may not be installed in every
environment. Mocking it at session level lets every test import the analyzer
cleanly without per-test ``patch.dict(sys.modules, ...)`` — which corrupts
``sys.modules`` on exit and forces expensive re-imports (pydantic root_model
KeyError) in subsequent tests.
"""

from __future__ import annotations

import sys
from unittest.mock import MagicMock

if "feedparser" not in sys.modules:
    sys.modules["feedparser"] = MagicMock()
