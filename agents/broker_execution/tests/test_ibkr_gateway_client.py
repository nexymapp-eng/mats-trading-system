from __future__ import annotations

from unittest.mock import patch

import httpx
import pytest

from agents.broker_execution.ibkr_gateway_client import (
    BrokerOrderNotSentError,
    BrokerOrderRejectedError,
    BrokerOrderUnknownOutcomeError,
    IBKRGatewayClient,
)
from shared import config as shared_config

ORDER_PATH = "/v1/api/iserver/account/U1234567/orders"
ORDER_PAYLOAD = {"orders": [{"cOID": "mats-test", "ticker": "AAPL", "side": "BUY"}]}


def test_gateway_reads_configured_url_and_enables_ssl_by_default() -> None:
    with (
        patch.object(
            shared_config, "IBKR_GATEWAY_URL", "https://gateway.example.test/"
        ),
        patch.object(shared_config, "IBKR_GATEWAY_CA_BUNDLE", None),
        patch.object(shared_config, "IBKR_GATEWAY_VERIFY_SSL", True),
    ):
        client = IBKRGatewayClient()

    assert client.base_url == "https://gateway.example.test"
    assert client._verify_ssl is True


def test_gateway_ssl_verification_requires_explicit_opt_out() -> None:
    with (
        patch.object(shared_config, "IBKR_GATEWAY_URL", "https://gateway.example.test"),
        patch.object(shared_config, "IBKR_GATEWAY_CA_BUNDLE", None),
        patch.object(shared_config, "IBKR_GATEWAY_VERIFY_SSL", False),
    ):
        client = IBKRGatewayClient()

    assert client._verify_ssl is False


def test_gateway_ca_bundle_enables_full_verification_against_proprietary_cert() -> None:
    """SESSION 17 (F12-1): a CA bundle path is passed to httpx `verify` verbatim."""
    with (
        patch.object(shared_config, "IBKR_GATEWAY_URL", "https://gateway.example.test"),
        patch.object(shared_config, "IBKR_GATEWAY_CA_BUNDLE", "/srv/certs/cacert.pem"),
        patch.object(shared_config, "IBKR_GATEWAY_VERIFY_SSL", True),
    ):
        client = IBKRGatewayClient()

    assert client._verify_ssl == "/srv/certs/cacert.pem"


class _RequestRecorder:
    """Counts requests per (method, path) and serves scripted responses."""

    def __init__(self, handler) -> None:
        self.handler = handler
        self.calls: list[tuple[str, str]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.method, request.url.path))
        return self.handler(request)

    def count(self, method: str, path: str) -> int:
        return sum(1 for m, p in self.calls if m == method and p == path)


def _client_with(recorder: _RequestRecorder) -> IBKRGatewayClient:
    """Build a gateway client whose transport is driven by the recorder."""
    client = IBKRGatewayClient(base_url="http://gateway.test", max_retries=2)

    def _get_client() -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=client.base_url,
            transport=httpx.MockTransport(recorder),
        )

    client._get_client = _get_client  # type: ignore[method-assign]
    return client


# ----------------------------------------------------------------------------
# B1 — no retry on the order-creating POST
# ----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_order_post_502_is_sent_exactly_once_and_is_unknown() -> None:
    """POST -> 502 must issue ONE request only and yield an UNDETERMINED outcome."""
    recorder = _RequestRecorder(lambda req: httpx.Response(502, text="Bad Gateway"))
    client = _client_with(recorder)

    with pytest.raises(BrokerOrderUnknownOutcomeError) as exc_info:
        await client.place_order("U1234567", ORDER_PAYLOAD)

    assert recorder.count("POST", ORDER_PATH) == 1
    assert "502" in exc_info.value.reason


@pytest.mark.asyncio
async def test_order_post_503_and_504_are_sent_exactly_once() -> None:
    for status in (503, 504):
        recorder = _RequestRecorder(
            lambda req, s=status: httpx.Response(s, text="unavailable")
        )
        client = _client_with(recorder)

        with pytest.raises(BrokerOrderUnknownOutcomeError):
            await client.place_order("U1234567", ORDER_PAYLOAD)

        assert recorder.count("POST", ORDER_PATH) == 1, f"status {status} was retried"


@pytest.mark.asyncio
async def test_order_post_timeout_is_not_retried_and_is_unknown() -> None:
    """A read timeout after dispatch must NOT re-POST and must not be a rejection."""

    def _handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("read timed out", request=request)

    recorder = _RequestRecorder(_handler)
    client = _client_with(recorder)

    with pytest.raises(BrokerOrderUnknownOutcomeError):
        await client.place_order("U1234567", ORDER_PAYLOAD)

    assert recorder.count("POST", ORDER_PATH) == 1


@pytest.mark.asyncio
async def test_order_post_connect_error_reports_not_sent() -> None:
    """A connect-phase failure proves no order exists -> BrokerOrderNotSentError."""

    def _handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    recorder = _RequestRecorder(_handler)
    client = _client_with(recorder)

    with pytest.raises(BrokerOrderNotSentError):
        await client.place_order("U1234567", ORDER_PAYLOAD)

    assert recorder.count("POST", ORDER_PATH) == 1


@pytest.mark.asyncio
async def test_idempotent_get_still_retries_transient_502() -> None:
    """GET is safe to retry: the existing policy is preserved."""
    responses = [
        httpx.Response(502, text="bad"),
        httpx.Response(200, json=[{"id": "U1"}]),
    ]

    def _handler(request: httpx.Request) -> httpx.Response:
        return responses.pop(0)

    recorder = _RequestRecorder(_handler)
    client = _client_with(recorder)

    accounts = await client.get_accounts()

    assert accounts == [{"id": "U1"}]
    assert recorder.count("GET", "/v1/api/portfolio/accounts") == 2


# ----------------------------------------------------------------------------
# B2 — HTTP 200 is not proof of acceptance
# ----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_http_200_with_error_body_is_rejected() -> None:
    recorder = _RequestRecorder(
        lambda req: httpx.Response(200, json={"error": "Insufficient buying power"})
    )
    client = _client_with(recorder)

    with pytest.raises(BrokerOrderRejectedError) as exc_info:
        await client.place_order("U1234567", ORDER_PAYLOAD)

    assert "Insufficient buying power" in str(exc_info.value.detail)


@pytest.mark.asyncio
async def test_http_200_with_rejected_status_is_rejected() -> None:
    recorder = _RequestRecorder(
        lambda req: httpx.Response(
            200, json=[{"order_id": "123", "order_status": "Rejected"}]
        )
    )
    client = _client_with(recorder)

    with pytest.raises(BrokerOrderRejectedError):
        await client.place_order("U1234567", ORDER_PAYLOAD)


@pytest.mark.asyncio
async def test_http_200_without_order_id_is_unknown_not_submitted() -> None:
    """No verifiable order ID -> UNKNOWN. Never a fake "SUBMITTED" identifier."""
    recorder = _RequestRecorder(lambda req: httpx.Response(200, json=[{"foo": "bar"}]))
    client = _client_with(recorder)

    with pytest.raises(BrokerOrderUnknownOutcomeError):
        await client.place_order("U1234567", ORDER_PAYLOAD)


@pytest.mark.asyncio
async def test_http_200_with_placeholder_order_id_is_unknown() -> None:
    recorder = _RequestRecorder(
        lambda req: httpx.Response(200, json=[{"order_id": "SUBMITTED"}])
    )
    client = _client_with(recorder)

    with pytest.raises(BrokerOrderUnknownOutcomeError):
        await client.place_order("U1234567", ORDER_PAYLOAD)


@pytest.mark.asyncio
async def test_http_200_with_valid_order_id_is_submitted() -> None:
    recorder = _RequestRecorder(
        lambda req: httpx.Response(
            200, json=[{"order_id": "999888", "order_status": "PreSubmitted"}]
        )
    )
    client = _client_with(recorder)

    result = await client.place_order("U1234567", ORDER_PAYLOAD)

    assert result["status"] == "submitted"
    assert result["order_id"] == "999888"
    assert recorder.count("POST", ORDER_PATH) == 1


@pytest.mark.asyncio
async def test_non_json_body_is_unknown() -> None:
    recorder = _RequestRecorder(lambda req: httpx.Response(200, text="<html>ok</html>"))
    client = _client_with(recorder)

    with pytest.raises(BrokerOrderUnknownOutcomeError):
        await client.place_order("U1234567", ORDER_PAYLOAD)


@pytest.mark.asyncio
async def test_reply_prompt_confirmation_is_sent_once_and_needs_real_order_id() -> None:
    """The reply POST is also non-idempotent: exactly once, and its body is validated."""

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == ORDER_PATH:
            return httpx.Response(
                200, json=[{"id": "prompt-1", "message": ["Confirm order?"]}]
            )
        return httpx.Response(
            200, json=[{"order_id": "777", "order_status": "Submitted"}]
        )

    recorder = _RequestRecorder(_handler)
    client = _client_with(recorder)

    result = await client.place_order("U1234567", ORDER_PAYLOAD)

    assert result["order_id"] == "777"
    assert result["reply_confirmed"] is True
    assert recorder.count("POST", ORDER_PATH) == 1
    assert recorder.count("POST", "/v1/api/iserver/reply/prompt-1") == 1


@pytest.mark.asyncio
async def test_reply_prompt_returning_rejection_is_rejected() -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == ORDER_PATH:
            return httpx.Response(
                200, json=[{"id": "prompt-1", "message": ["Confirm order?"]}]
            )
        return httpx.Response(
            200, json=[{"order_id": "777", "order_status": "Rejected"}]
        )

    recorder = _RequestRecorder(_handler)
    client = _client_with(recorder)

    with pytest.raises(BrokerOrderRejectedError):
        await client.place_order("U1234567", ORDER_PAYLOAD)


@pytest.mark.asyncio
async def test_order_post_http_400_is_explicit_rejection() -> None:
    recorder = _RequestRecorder(lambda req: httpx.Response(400, text="bad request"))
    client = _client_with(recorder)

    with pytest.raises(BrokerOrderRejectedError):
        await client.place_order("U1234567", ORDER_PAYLOAD)

    assert recorder.count("POST", ORDER_PATH) == 1


@pytest.mark.asyncio
async def test_order_post_http_429_is_unknown_not_rejection() -> None:
    """429 is ambiguous about whether IBKR saw the order: never a rejection."""
    recorder = _RequestRecorder(lambda req: httpx.Response(429, text="slow down"))
    client = _client_with(recorder)

    with pytest.raises(BrokerOrderUnknownOutcomeError):
        await client.place_order("U1234567", ORDER_PAYLOAD)

    assert recorder.count("POST", ORDER_PATH) == 1


@pytest.mark.asyncio
async def test_reply_prompt_risk_warning_rejected() -> None:
    """A reply prompt warning about margin/deficit is rejected without sending confirmation (defect B7)."""

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == ORDER_PATH:
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "prompt-risk-1",
                        "message": [
                            "Margin requirement exceeds available purchasing power and deficit detected"
                        ],
                    }
                ],
            )
        return httpx.Response(200, json=[{"order_id": "777"}])

    recorder = _RequestRecorder(_handler)
    client = _client_with(recorder)

    with pytest.raises(BrokerOrderRejectedError) as exc_info:
        await client.place_order("U1234567", ORDER_PAYLOAD)

    assert "Risk warning" in str(exc_info.value)
    # The confirmation reply must NOT have been sent!
    assert recorder.count("POST", "/v1/api/iserver/reply/prompt-risk-1") == 0


@pytest.mark.asyncio
async def test_reply_prompt_unknown_rejected() -> None:
    """An unknown/unapproved reply prompt is rejected for fail-safety (defect B7)."""

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == ORDER_PATH:
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "prompt-unknown-1",
                        "message": [
                            "Some unrecognized strange broker disclaimer 12345"
                        ],
                    }
                ],
            )
        return httpx.Response(200, json=[{"order_id": "777"}])

    recorder = _RequestRecorder(_handler)
    client = _client_with(recorder)

    with pytest.raises(BrokerOrderRejectedError) as exc_info:
        await client.place_order("U1234567", ORDER_PAYLOAD)

    assert "Unknown/unapproved prompt" in str(exc_info.value)
    assert recorder.count("POST", "/v1/api/iserver/reply/prompt-unknown-1") == 0


@pytest.mark.asyncio
async def test_http_401_raises_broker_session_expired_error() -> None:
    """HTTP 401 raises BrokerSessionExpiredError (defect B9)."""
    from agents.broker_execution.ibkr_gateway_client import BrokerSessionExpiredError

    recorder = _RequestRecorder(
        lambda req: httpx.Response(401, text="Unauthorized / session expired")
    )
    client = _client_with(recorder)

    with pytest.raises(BrokerSessionExpiredError):
        await client.get_account_summary("U1234567")


@pytest.mark.asyncio
async def test_get_positions_pagination() -> None:
    """get_positions (page=None) paginates until less than full page / empty (defect B9)."""

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/positions/0"):
            return httpx.Response(
                200, json=[{"ticker": f"SYM_{i}", "position": 1.0} for i in range(30)]
            )
        elif request.url.path.endswith("/positions/1"):
            return httpx.Response(200, json=[{"ticker": "SYM_30", "position": 2.0}])
        return httpx.Response(200, json=[])

    recorder = _RequestRecorder(_handler)
    client = _client_with(recorder)

    positions = await client.get_positions("U1234567")
    assert len(positions) == 31
    assert recorder.count("GET", "/v1/api/portfolio/U1234567/positions/0") == 1
    assert recorder.count("GET", "/v1/api/portfolio/U1234567/positions/1") == 1
