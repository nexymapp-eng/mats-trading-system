"""Functional smoke test for MATS backend services.

Exercises real service endpoints (not just /health) to catch broken
workflow output that a plain health check would miss. Exits non-zero if
any functional check failed so it can gate deployments.

Ports come from shared.config (the single source of configuration) so the
smoke test can never drift from the ports the agents actually bind.
Failures are collected and reported at the end instead of stopping at the
first failing check (SM13).

Usage:
    python -m scripts.smoke_test
    python -m scripts.smoke_test --base-url http://localhost:8000
"""

from __future__ import annotations

import argparse
import sys
from typing import Any

import httpx

from shared.config import (
    AGENT_HOST,
    BROKER_PORT,
    IBKR_GATEWAY_URL,
    NEWS_PORT,
    ORCHESTRATOR_PORT,
    RISK_PORT,
    SHARIAH_PORT,
    TECHNICAL_PORT,
)

TIMEOUT = 60


def _base_url(host: str, port: int) -> str:
    return f"http://{host}:{port}"


def _fail(message: str) -> None:
    print(f"FAIL: {message}")
    sys.exit(1)


def _check(failures: list[str], label: str, ok: bool, detail: str = "") -> None:
    status = "OK" if ok else "FAIL"
    print(f"[{status}] {label}{(' - ' + detail) if detail else ''}")
    if not ok:
        failures.append(label)


def _get(client: httpx.Client, path: str) -> dict[str, Any]:
    resp = client.get(path)
    resp.raise_for_status()
    return resp.json()


def _post(
    client: httpx.Client, path: str, json_body: dict[str, Any] | None = None
) -> dict[str, Any]:
    try:
        resp = client.post(path, json=json_body or {})
        resp.raise_for_status()
        return resp.json()
    except httpx.HTTPStatusError as exc:
        _fail(f"{path} returned {exc.response.status_code}: {exc.response.text[:200]}")
    except (httpx.TimeoutException, httpx.ConnectError) as exc:
        _fail(f"{path} request failed: {exc}")
    return {}


def main() -> None:
    parser = argparse.ArgumentParser(description="MATS functional smoke test")
    parser.add_argument(
        "--base-url", default=None, help="Override orchestrator base URL"
    )
    parser.add_argument("--halal-symbol", default="AAPL")
    parser.add_argument("--haram-symbol", default="LVS")
    parser.add_argument("--crypto-symbol", default="BTCUSDT")
    args = parser.parse_args()

    # All service URLs derive from shared.config — no hardcoded ports here.
    base = (args.base_url or _base_url(AGENT_HOST, ORCHESTRATOR_PORT)).rstrip("/")
    shariah_base = _base_url(AGENT_HOST, SHARIAH_PORT)
    tech_base = _base_url(AGENT_HOST, TECHNICAL_PORT)
    news_base = _base_url(AGENT_HOST, NEWS_PORT)
    risk_base = _base_url(AGENT_HOST, RISK_PORT)
    broker_base = _base_url(AGENT_HOST, BROKER_PORT)

    headers = {}
    api_key = _env("MATS_API_KEY")
    if api_key:
        headers["X-API-Key"] = api_key

    failures: list[str] = []

    with (
        httpx.Client(base_url=base, timeout=TIMEOUT, headers=headers) as client,
        httpx.Client(
            base_url=shariah_base, timeout=TIMEOUT, headers=headers
        ) as shariah_client,
        httpx.Client(
            base_url=tech_base, timeout=TIMEOUT, headers=headers
        ) as tech_client,
        httpx.Client(
            base_url=news_base, timeout=TIMEOUT, headers=headers
        ) as news_client,
        httpx.Client(
            base_url=risk_base, timeout=TIMEOUT, headers=headers
        ) as risk_client,
        httpx.Client(
            base_url=broker_base, timeout=TIMEOUT, headers=headers
        ) as broker_client,
    ):
        print("== MATS Functional Smoke Test ==")

        _check(
            failures,
            "orchestrator /health",
            _ok(_get(client, "/health"), "status", "healthy"),
        )
        summary = _get(client, "/status/summary")
        _check(
            failures,
            "orchestrator /status/summary",
            "portfolio_balance" in summary or "current_balance" in str(summary),
        )

        shariah_halal = _get(shariah_client, f"/compliance/{args.halal_symbol}")
        _check(
            failures,
            f"shariah halal ({args.halal_symbol})",
            _ok(shariah_halal, "data.status", "halal"),
            detail=str(shariah_halal.get("data", {}).get("status")),
        )

        shariah_haram = _get(shariah_client, f"/compliance/{args.haram_symbol}")
        _check(
            failures,
            f"shariah haram ({args.haram_symbol})",
            _ok(shariah_haram, "data.status", "haram"),
            detail=str(shariah_haram.get("data", {}).get("status")),
        )

        tech = _post(
            tech_client,
            "/analyze",
            {
                "symbol": args.crypto_symbol,
                "asset_type": "crypto",
                "timeframes": ["1h"],
            },
        )
        _check(
            failures,
            f"technical analysis ({args.crypto_symbol})",
            _ok(tech, "data.direction"),
            detail=str(tech.get("data", {}).get("direction")),
        )

        sent = _post(
            news_client,
            "/analyze",
            {"symbol": args.crypto_symbol},
        )
        _check(
            failures,
            f"news/sentiment ({args.crypto_symbol})",
            _ok(sent, "data.sentiment"),
            detail=str(sent.get("data", {}).get("sentiment")),
        )

        cooldown = _get(risk_client, f"/cooldown/check/{args.crypto_symbol}")
        _check(
            failures,
            f"risk /cooldown/check ({args.crypto_symbol})",
            "is_blocked" in cooldown,
            detail=str(cooldown.get("reason")),
        )

        heat = _get(risk_client, "/portfolio/heat")
        _check(
            failures,
            "risk /portfolio/heat",
            "heat_level" in heat
            or "level" in heat
            or "portfolio_heat_pct" in str(heat),
        )

        # The broker execution agent must appear wherever the other agents do
        # (SESSION 12 — "broker يظهر 8006 حيث يلزم").
        broker_health = _get(broker_client, "/health")
        _check(
            failures,
            "broker_execution /health",
            broker_health.get("status") is not None,
        )

        # SESSION 17 (F12-1): the smoke test reads the gateway URL from the
        # same configuration source (shared.config) and reports the broker's
        # gateway/session state. Session expiry is an operational state (not a
        # smoke failure) but schema drift on these fields is.
        gateway_connected = broker_health.get("gateway_connected")
        session_valid = broker_health.get("session_valid")
        _check(
            failures,
            "broker /health reports gateway/session fields",
            isinstance(gateway_connected, bool) and isinstance(session_valid, bool),
            detail=f"IBKR_GATEWAY_URL={IBKR_GATEWAY_URL}",
        )
        if gateway_connected is False:
            print(
                f"[WARN] broker cannot reach the IBKR gateway ({IBKR_GATEWAY_URL}) — "
                "expected if IBeam is not running on this host"
            )

    print("-" * 60)
    if failures:
        print(f"== {len(failures)} functional smoke check(s) FAILED ==")
        for label in failures:
            print(f"  - {label}")
        sys.exit(1)
    print("== All functional smoke checks passed ==")


def _env(name: str) -> str | None:
    import os

    return os.environ.get(name)


def _ok(payload: dict[str, Any], dotted: str, expected: str | None = None) -> bool:
    cur: Any = payload
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return False
        cur = cur[part]
    if expected is None:
        return cur is not None
    return cur == expected


if __name__ == "__main__":
    main()
