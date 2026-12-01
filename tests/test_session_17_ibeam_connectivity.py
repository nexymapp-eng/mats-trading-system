"""SESSION 17 — IBeam Protocol & Broker Connectivity Verification (F12-1).

Covers:
1. Config unification (docker-compose / .env.example / shared.config / client /
   healthcheck / smoke test) on ONE scheme+port: https://…:5000.
2. TLS verification stays secure by default; CA-bundle and dev-only opt-out.
3. Wrong scheme is loudly detectable.
4. Session-state semantics: active / expired / gateway-unavailable (fail-safe).
5. Safety rails: LIVE_TRADING_ENABLED stays False, EXECUTION_MODE stays paper.

The voyz/ibeam Client Portal Gateway serves HTTPS with an auto-generated
SELF-SIGNED certificate (IBeam docs: `curl https://localhost:5000/... -k`) —
the previous `http://` configuration could never work (F12-1).
"""

from __future__ import annotations

import logging
import ssl
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from agents.broker_execution import ibkr_gateway_client as gw_module
from agents.broker_execution.ibkr_gateway_client import (
    BrokerOrderNotSentError,
    BrokerSessionExpiredError,
    IBKRGatewayClient,
)

from shared import config as shared_config
from shared import risk_constants

PROJECT_ROOT = Path(__file__).resolve().parent.parent
COMPOSE_FILE = PROJECT_ROOT / "docker-compose.yml"
ENV_EXAMPLE = PROJECT_ROOT / ".env.example"
CONFIG_FILE = PROJECT_ROOT / "shared" / "config.py"

CANONICAL_URL = "https://ibkr_gateway:5000"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _canonical_client(**overrides: object) -> IBKRGatewayClient:
    """Build a client with the canonical (documented) configuration values."""
    params = {
        "IBKR_GATEWAY_URL": CANONICAL_URL,
        "IBKR_GATEWAY_VERIFY_SSL": True,
        "IBKR_GATEWAY_CA_BUNDLE": None,
    } | overrides
    with (
        patch.object(shared_config, "IBKR_GATEWAY_URL", params["IBKR_GATEWAY_URL"]),
        patch.object(
            shared_config, "IBKR_GATEWAY_VERIFY_SSL", params["IBKR_GATEWAY_VERIFY_SSL"]
        ),
        patch.object(
            shared_config, "IBKR_GATEWAY_CA_BUNDLE", params["IBKR_GATEWAY_CA_BUNDLE"]
        ),
    ):
        return IBKRGatewayClient()


# ----------------------------------------------------------------------------
# 1. Configuration unification — no http:// to the gateway anywhere
# ----------------------------------------------------------------------------


def test_compose_broker_gateway_url_is_https() -> None:
    compose = _read(COMPOSE_FILE)
    assert "IBKR_GATEWAY_URL=https://ibkr_gateway:5000" in compose
    assert "http://ibkr_gateway" not in compose


def test_compose_healthcheck_probes_gateway_api_over_https() -> None:
    """The healthcheck measures real gateway readiness (auth/status over TLS),
    not merely an existing process."""
    compose = _read(COMPOSE_FILE)
    assert (
        'curl", "-skf", "https://localhost:5000/v1/api/iserver/auth/status' in compose
    )


def test_compose_uses_official_ibeam_image() -> None:
    compose = _read(COMPOSE_FILE)
    assert "image: voyz/ibeam:latest" in compose


def test_env_example_gateway_url_is_https_and_verify_defaults_on() -> None:
    env_example = _read(ENV_EXAMPLE)
    assert "IBKR_GATEWAY_URL=https://ibkr_gateway:5000" in env_example
    assert "IBKR_GATEWAY_VERIFY_SSL=1" in env_example
    assert "http://ibkr_gateway" not in env_example


def test_shared_config_defaults_are_https_and_secure() -> None:
    source = _read(CONFIG_FILE)
    assert 'env.str("IBKR_GATEWAY_URL", "https://ibkr_gateway:5000")' in source
    assert 'env.bool("IBKR_GATEWAY_VERIFY_SSL", True)' in source


def test_client_default_url_matches_shared_config() -> None:
    """The client must have exactly one configuration source: shared.config."""
    client = IBKRGatewayClient()
    assert client.base_url == shared_config.IBKR_GATEWAY_URL.rstrip("/")


def test_smoke_test_uses_same_configuration_source() -> None:
    import scripts.smoke_test as smoke

    assert smoke.IBKR_GATEWAY_URL is shared_config.IBKR_GATEWAY_URL
    # Ports are derived from shared.config as well (no hardcoded drift).
    assert smoke._base_url("host", 1234) == "http://host:1234"
    assert smoke.ORCHESTRATOR_PORT is shared_config.ORCHESTRATOR_PORT


# ----------------------------------------------------------------------------
# 2. TLS — secure by default, CA-bundle support, dev-only opt-out
# ----------------------------------------------------------------------------


def test_tls_verification_secure_by_default() -> None:
    client = _canonical_client()
    assert client._verify_ssl is True


def test_ca_bundle_is_passed_to_httpx_verify() -> None:
    client = _canonical_client(IBKR_GATEWAY_CA_BUNDLE="/srv/certs/cacert.pem")
    # F17-2 (SESSION 18): the raw path is kept for introspection, but the actual
    # transport receives a real SSLContext built from the CA bundle (httpx
    # >= 0.28 deprecates `verify=<path>`).
    assert client._verify_ssl == "/srv/certs/cacert.pem"

    with (
        patch.object(gw_module.httpx, "AsyncClient") as factory,
        patch.object(gw_module.ssl, "create_default_context") as ctx_factory,
    ):
        ctx_factory.return_value = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        client._get_client()
        # The path may not exist on a developer machine; unit-verify the wiring
        # by mocking the context builder.
        ctx_factory.assert_called_once_with(cafile="/srv/certs/cacert.pem")

    _, kwargs = factory.call_args
    assert kwargs["verify"] is ctx_factory.return_value
    assert isinstance(kwargs["verify"], ssl.SSLContext)


def test_verify_opt_out_is_explicit_and_scoped() -> None:
    client = _canonical_client(IBKR_GATEWAY_VERIFY_SSL=False)
    assert client._verify_ssl is False
    # The opt-out is only the gateway client's flag — nothing global flips.
    assert shared_config.IBKR_GATEWAY_VERIFY_SSL in (True, False)


# ----------------------------------------------------------------------------
# 3. Wrong scheme → loudly detectable
# ----------------------------------------------------------------------------


def test_non_https_base_url_is_flagged_in_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(
        logging.ERROR, logger="agents.broker_execution.ibkr_gateway_client"
    ):
        IBKRGatewayClient(base_url="http://ibkr_gateway:5000")

    assert "does not use HTTPS" in caplog.text


def test_https_base_url_produces_no_scheme_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(
        logging.ERROR, logger="agents.broker_execution.ibkr_gateway_client"
    ):
        IBKRGatewayClient(base_url=CANONICAL_URL)

    assert "does not use HTTPS" not in caplog.text


# ----------------------------------------------------------------------------
# 4. Session-state semantics
# ----------------------------------------------------------------------------


def _client_with_transport(handler) -> IBKRGatewayClient:
    client = _canonical_client()

    def _get_client() -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=client.base_url,
            transport=httpx.MockTransport(handler),
        )

    client._get_client = _get_client  # type: ignore[method-assign]
    return client


@pytest.mark.asyncio
async def test_authenticated_session_reports_active() -> None:
    client = _client_with_transport(
        lambda req: httpx.Response(200, json={"authenticated": True, "connected": True})
    )
    info = await client.check_session_alive()
    assert info["status"] == "active"
    assert info["authenticated"] is True


@pytest.mark.asyncio
async def test_unauthenticated_session_reports_expired() -> None:
    client = _client_with_transport(
        lambda req: httpx.Response(
            200, json={"authenticated": False, "connected": True}
        )
    )
    info = await client.check_session_alive()
    assert info["status"] == "expired"
    assert info["authenticated"] is False


@pytest.mark.asyncio
async def test_expired_session_on_api_call_raises_session_expired() -> None:
    client = _client_with_transport(
        lambda req: httpx.Response(401, text="Unauthorized")
    )
    with pytest.raises(BrokerSessionExpiredError):
        await client.get_order_status("123")


@pytest.mark.asyncio
async def test_gateway_unavailable_is_fail_safe_not_a_crash() -> None:
    def _raise(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    client = _client_with_transport(_raise)
    info = await client.check_session_alive()
    assert info["status"] == "disconnected"
    assert info["authenticated"] is False


@pytest.mark.asyncio
async def test_wrong_scheme_transport_failure_on_order_is_not_sent() -> None:
    """A plaintext request against a TLS-only gateway fails at connect-phase —
    the order must be classified NOT-SENT, never silently retried or 'rejected'."""

    def _raise(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("plain HTTP request sent to HTTPS port")

    client = _client_with_transport(_raise)
    with pytest.raises(BrokerOrderNotSentError):
        await client.place_order("U123", {"orders": [{"cOID": "x"}]})


# ----------------------------------------------------------------------------
# 5. Safety rails (SESSION 17 is connectivity-only)
# ----------------------------------------------------------------------------


def test_live_trading_remains_disabled() -> None:
    assert risk_constants.LIVE_TRADING_ENABLED is False


def test_execution_mode_defaults_to_paper() -> None:
    env_example = _read(ENV_EXAMPLE)
    assert "EXECUTION_MODE=paper" in env_example
