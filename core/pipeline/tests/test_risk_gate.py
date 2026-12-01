"""P0-6 failure-scenario tests for the risk gate (FIX-A1, rule R2).

The three session-mandated scenarios:
1. a simulated timeout on a risk check → classified REJECT (G0-6 basis);
2. a database connection drop during the decision → no trade + log record
   + the system keeps running (G0-5 basis);
3. a cooldown read failure → the symbol stays blocked (legacy-inverse
   semantics, session step 2).

Plus the structural guard required by session step 4: zero lenient
failure markers anywhere in ``core/`` — the tokens are assembled by
concatenation so this file does not itself trip the raw grep evidence run
in the session report.
"""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from core.pipeline.risk_gate import (
    COOLDOWN_STATE_UNAVAILABLE,
    RISK_CHECK_UNAVAILABLE,
    RiskCheckAvailable,
    RiskCheckUnavailable,
    evaluate_cooldown,
    run_risk_check,
)
from core.risk.cooldown import CooldownConfig, CooldownRecord

GATE_LOGGER = "core.pipeline.risk_gate"
NOW = datetime(2026, 9, 12, 15, 0, tzinfo=UTC)


def _healthy_check() -> str:
    return "ok"


def _cooldown_config() -> CooldownConfig:
    return CooldownConfig(hours_after_trade_close=4.0)


class TestGateMisuse:
    """The gate itself must refuse a meaningless configuration."""

    def test_empty_check_name_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="check_name"):
            run_risk_check(_healthy_check, check_name="  ", timeout_s=5.0)

    def test_non_positive_timeout_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="timeout_s"):
            run_risk_check(_healthy_check, check_name="risk_assess", timeout_s=0.0)


class TestTimeoutScenario:
    """Session scenario 1 — simulated timeout → classified REJECT (G0-6)."""

    def test_timeout_is_classified_reject_and_logged(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        def slow_check() -> str:
            time.sleep(1.0)  # 20x the injected deadline — no flake margin risk.
            return "must never be used"

        with caplog.at_level(logging.ERROR, logger=GATE_LOGGER):
            outcome = run_risk_check(
                slow_check, check_name="risk_assess", timeout_s=0.05
            )

        assert isinstance(outcome, RiskCheckUnavailable)
        assert outcome.check_name == "risk_assess"
        assert outcome.reject_reason == RISK_CHECK_UNAVAILABLE
        assert outcome.failure_kind == "timeout"
        assert "TimeoutError" in outcome.error_summary
        # The log record is part of the acceptance evidence (H2).
        assert "risk_check_unavailable" in caplog.text
        assert "risk_assess" in caplog.text
        assert "TimeoutError" in caplog.text


class TestDbDropScenario:
    """Session scenario 2 — connection drop → no trade + log + continue (G0-5)."""

    def test_connection_drop_rejects_logs_and_system_continues(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        def db_down() -> str:
            raise ConnectionError("db connection reset during decision")

        with caplog.at_level(logging.ERROR, logger=GATE_LOGGER):
            outcome = run_risk_check(db_down, check_name="risk_assess", timeout_s=5.0)

        assert isinstance(outcome, RiskCheckUnavailable)
        assert outcome.reject_reason == RISK_CHECK_UNAVAILABLE
        assert outcome.failure_kind == "connection_error"
        assert "ConnectionError" in outcome.error_summary
        assert "risk_check_unavailable" in caplog.text
        assert "risk_assess" in caplog.text

        # The system keeps running: no exception escaped the gate above, and
        # the next decision cycle with a healthy data source passes the gate.
        healthy = run_risk_check(
            _healthy_check, check_name="risk_assess", timeout_s=5.0
        )
        assert isinstance(healthy, RiskCheckAvailable)
        assert healthy.result == "ok"
        assert healthy.check_name == "risk_assess"

    def test_driver_style_db_exception_is_also_classified_reject(self) -> None:
        class FakeDatabaseError(Exception):
            """Stand-in for a driver-specific error (psycopg-style hierarchy)."""

        def db_error() -> str:
            raise FakeDatabaseError("connection refused")

        outcome = run_risk_check(db_error, check_name="heat", timeout_s=5.0)

        assert isinstance(outcome, RiskCheckUnavailable)
        assert outcome.reject_reason == RISK_CHECK_UNAVAILABLE
        assert outcome.failure_kind == "unexpected_error"
        assert "FakeDatabaseError" in outcome.error_summary

    def test_error_summary_is_one_line_and_bounded(self) -> None:
        def verbose_failure() -> str:
            raise ConnectionError("boom\n" + "x" * 500)

        outcome = run_risk_check(verbose_failure, check_name="heat", timeout_s=5.0)

        assert isinstance(outcome, RiskCheckUnavailable)
        assert "\n" not in outcome.error_summary
        assert len(outcome.error_summary) < 300


class TestCooldownFailClosed:
    """Session scenario 3 — a failed cooldown read means the symbol is blocked."""

    def test_read_failure_means_cooldown_exists(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        def db_down() -> list[CooldownRecord]:
            raise OSError("trade_cooldowns unreachable")

        with caplog.at_level(logging.ERROR, logger=GATE_LOGGER):
            verdict = evaluate_cooldown(
                db_down,
                symbol="AAPL",
                now=NOW,
                config=_cooldown_config(),
                timeout_s=5.0,
            )

        assert verdict.blocked is True
        assert verdict.reason == COOLDOWN_STATE_UNAVAILABLE
        assert verdict.unblocks_at is None
        assert "OSError" in (verdict.error_summary or "")
        assert "risk_check_unavailable" in caplog.text

    def test_timeout_on_read_means_cooldown_exists(self) -> None:
        def slow_read() -> list[CooldownRecord]:
            time.sleep(1.0)  # 20x the injected deadline.
            return []

        verdict = evaluate_cooldown(
            slow_read,
            symbol="AAPL",
            now=NOW,
            config=_cooldown_config(),
            timeout_s=0.05,
        )

        assert verdict.blocked is True
        assert verdict.reason == COOLDOWN_STATE_UNAVAILABLE

    def test_evaluation_failure_means_cooldown_exists(self) -> None:
        # A record that fails the pure kernel's validation (naive expiry)
        # must block too: incomprehensible input is never free-to-enter.
        def unreadable_record() -> list[CooldownRecord]:
            return [
                CooldownRecord(
                    symbol="AAPL",
                    trade_id="t-1",
                    cooldown_until=NOW.replace(tzinfo=None),  # naive — rejected
                )
            ]

        verdict = evaluate_cooldown(
            unreadable_record,
            symbol="AAPL",
            now=NOW,
            config=_cooldown_config(),
            timeout_s=5.0,
        )

        assert verdict.blocked is True
        assert verdict.reason == COOLDOWN_STATE_UNAVAILABLE

    def test_healthy_read_passes_the_pure_decision_through(self) -> None:
        blocked_records = [
            CooldownRecord(
                symbol="AAPL", trade_id="t-1", cooldown_until=NOW + timedelta(hours=1)
            )
        ]
        blocked = evaluate_cooldown(
            lambda: blocked_records,
            symbol="AAPL",
            now=NOW,
            config=_cooldown_config(),
            timeout_s=5.0,
        )
        assert blocked.blocked is True
        assert blocked.reason == "cooldown_active"
        assert blocked.unblocks_at == NOW + timedelta(hours=1)
        assert blocked.error_summary is None

        expired_records = [
            CooldownRecord(
                symbol="AAPL", trade_id="t-1", cooldown_until=NOW - timedelta(hours=1)
            )
        ]
        expired = evaluate_cooldown(
            lambda: expired_records,
            symbol="AAPL",
            now=NOW,
            config=_cooldown_config(),
            timeout_s=5.0,
        )
        assert expired.blocked is False
        assert expired.reason == "not_blocked"

        no_records: list[CooldownRecord] = []
        none_record = evaluate_cooldown(
            lambda: no_records,
            symbol="AAPL",
            now=NOW,
            config=_cooldown_config(),
            timeout_s=5.0,
        )
        assert none_record.blocked is False
        assert none_record.reason == "not_blocked"
        assert none_record.unblocks_at is None


class TestStructuralNoFailOpen:
    """Session step 4 — the permanent guard behind the report's grep evidence."""

    def test_no_lenient_failure_markers_in_core(self) -> None:
        # Resolve core/ from this file's location: core/pipeline/tests/.
        package_dir = Path(__file__).resolve().parents[2]
        forbidden = [
            "fail_" + "open",
            "fail-" + "open",
            "FAIL-" + "OPEN",
            "PR" + "OCEED",
        ]
        offenders: list[str] = []
        for path in sorted(package_dir.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            text = path.read_text(encoding="utf-8")
            for token in forbidden:
                if token in text:
                    offenders.append(f"{path.relative_to(package_dir)}:{token}")
        assert offenders == []
