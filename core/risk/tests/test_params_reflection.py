"""Params-reflection tests for core/risk (P0-4 acceptance criterion 3).

The governing property: changing a value in params.yaml must change
core/risk behaviour with ZERO code changes. Each test writes a mutated
copy of the repo params.yaml (same helper pattern as the core/config
tests), loads it through the real loader, builds the thresholds via the
``from_params`` constructors, and observes the behavioural flip. Also
pins the new schema's failure cases (heat ordering, negative windows)
at loader level.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest
import yaml
from core.config.params import DEFAULT_PARAMS_PATH, ParamsError, load_params
from core.risk import cooldown as cd
from core.risk import heat as ht
from core.risk import limits as rl

if TYPE_CHECKING:
    from pathlib import Path

REPO_PARAMS = DEFAULT_PARAMS_PATH
CLOSED_AT = datetime(2026, 9, 11, 10, 0, tzinfo=UTC)


def _write_params(tmp_path: Path, overrides: dict[str, Any]) -> Path:
    """Write a mutated copy of the repo params.yaml into tmp_path."""
    raw: dict[str, Any] = yaml.safe_load(REPO_PARAMS.read_text(encoding="utf-8"))
    for dotted, value in overrides.items():
        target: dict[str, Any] = raw
        parts = dotted.split(".")
        for part in parts[:-1]:
            target = target[part]
        target[parts[-1]] = value
    path = tmp_path / "params.yaml"
    path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    return path


class TestFromParamsUsesRepoValues:
    def test_limits_from_repo_params(self) -> None:
        params = load_params(REPO_PARAMS)
        limits = rl.RiskLimits.from_params(params)
        assert limits.max_concurrent == params.risk.position.max_concurrent
        assert (
            limits.max_notional_pct_of_equity
            == params.risk.position.max_notional_pct_of_equity
        )
        assert limits.daily_halt_pct == params.risk.stops.daily_halt_pct
        assert limits.weekly_halt_pct == params.risk.stops.weekly_halt_pct
        assert limits.kill_switch_pct == params.risk.stops.kill_switch_pct
        assert limits.three_losing_days_pause is True

    def test_heat_from_repo_params(self) -> None:
        params = load_params(REPO_PARAMS)
        thresholds = ht.HeatThresholds.from_params(params)
        assert thresholds.warm == params.risk.heat.warm
        assert thresholds.hot == params.risk.heat.hot
        assert thresholds.critical == params.risk.heat.critical

    def test_cooldown_from_repo_params(self) -> None:
        params = load_params(REPO_PARAMS)
        config = cd.CooldownConfig.from_params(params)
        assert config.hours_after_trade_close == float(
            params.risk.cooldown_after_trade_close_hours
        )


class TestParamsChangeFlipsBehaviour:
    """Criterion 3: params → behaviour, without touching any code."""

    def test_concurrency_cap_change_flips_gate(self, tmp_path: Path) -> None:
        repo = rl.RiskLimits.from_params(load_params(REPO_PARAMS))
        mutated = rl.RiskLimits.from_params(
            load_params(_write_params(tmp_path, {"risk.position.max_concurrent": 6}))
        )
        # Five open positions: blocked under the repo cap (4), allowed at 6.
        assert rl.check_concurrent_positions(5, repo).allowed is False
        assert rl.check_concurrent_positions(5, mutated).allowed is True

    def test_notional_cap_change_flips_ceiling(self, tmp_path: Path) -> None:
        repo = rl.RiskLimits.from_params(load_params(REPO_PARAMS))
        mutated = rl.RiskLimits.from_params(
            load_params(
                _write_params(
                    tmp_path, {"risk.position.max_notional_pct_of_equity": 0.25}
                )
            )
        )
        # 1000 equity: the same 300 proposal caps at 400 (repo) / 250 (mutated).
        assert rl.apply_notional_cap(300.0, 1000.0, repo) == 300.0
        assert rl.apply_notional_cap(300.0, 1000.0, mutated) == 250.0

    def test_heat_critical_change_flips_classification(self, tmp_path: Path) -> None:
        repo = ht.HeatThresholds.from_params(load_params(REPO_PARAMS))
        mutated = ht.HeatThresholds.from_params(
            load_params(_write_params(tmp_path, {"risk.heat.critical": 0.80}))
        )
        # risk 0.65 / gross 0.65: CRITICAL at repo backstop 0.60, HOT at 0.80.
        assert ht.classify_heat(0.65, 0.65, repo) is ht.HeatLevel.CRITICAL
        assert ht.classify_heat(0.65, 0.65, mutated) is ht.HeatLevel.HOT

    def test_cooldown_window_change_flips_block(self, tmp_path: Path) -> None:
        repo = cd.CooldownConfig.from_params(load_params(REPO_PARAMS))
        mutated = cd.CooldownConfig.from_params(
            load_params(
                _write_params(tmp_path, {"risk.cooldown_after_trade_close_hours": 8})
            )
        )
        record_4h = cd.CooldownRecord(
            symbol="AAPL",
            trade_id="t1",
            cooldown_until=cd.cooldown_expiry(CLOSED_AT, repo),
        )
        record_8h = cd.CooldownRecord(
            symbol="AAPL",
            trade_id="t1",
            cooldown_until=cd.cooldown_expiry(CLOSED_AT, mutated),
        )
        now = datetime(2026, 9, 11, 15, 0, tzinfo=UTC)  # 5h after close
        # 15:00 is past the 4h expiry but inside the 8h window.
        assert cd.is_symbol_blocked(record_4h, "AAPL", now).is_blocked is False
        assert cd.is_symbol_blocked(record_8h, "AAPL", now).is_blocked is True


class TestNewSchemaRejections:
    """The loader refuses malformed heat/cooldown values (fail-closed)."""

    def test_heat_ordering_violation_rejected(self, tmp_path: Path) -> None:
        with pytest.raises(ParamsError, match="warm < hot < critical"):
            load_params(
                _write_params(
                    tmp_path,
                    {
                        "risk.heat.warm": 0.50,
                        "risk.heat.hot": 0.40,
                        "risk.heat.critical": 0.60,
                    },
                )
            )

    def test_heat_value_out_of_range_rejected(self, tmp_path: Path) -> None:
        with pytest.raises(ParamsError, match="must be in"):
            load_params(
                _write_params(tmp_path, {"risk.heat.critical": 1.5}),
            )

    def test_negative_trade_cooldown_rejected(self, tmp_path: Path) -> None:
        with pytest.raises(ParamsError, match="cooldown_after_trade_close_hours"):
            load_params(
                _write_params(tmp_path, {"risk.cooldown_after_trade_close_hours": -1})
            )
