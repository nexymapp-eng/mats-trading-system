"""Gemma advisor: reports, alerts, why-wrong — never called from the
pipeline (R7).

Session P0-13 (FIX-A9): this package is the reporting layer. It WRITES
``ai_advisory_log`` and never feeds the decision path:
``core/strategy/`` and ``core/pipeline/`` must not import anything from
``core.advisor`` — the automated import-graph guard
(``core/pipeline/tests/test_ai_isolation.py``) fails the build if they
do. The legacy selective AI cache (low-confidence directional skip) was
deliberately NOT ported — its directional bias is the defect FIX-A9
removes.
"""

from core.advisor.advisory import (
    ADVISORY_TABLE,
    AdvisoryBudgetExhausted,
    AdvisoryRecord,
    build_advisory_record,
    check_daily_budget,
    write_advisory_log,
)
from core.advisor.sentiment_report import (
    build_news_fingerprint,
    calculate_credibility_score,
    neutral_result,
    parse_ai_result,
    sanitize_json_response,
)

__all__ = [
    "ADVISORY_TABLE",
    "AdvisoryBudgetExhausted",
    "AdvisoryRecord",
    "build_advisory_record",
    "build_news_fingerprint",
    "calculate_credibility_score",
    "check_daily_budget",
    "neutral_result",
    "parse_ai_result",
    "sanitize_json_response",
    "write_advisory_log",
]
