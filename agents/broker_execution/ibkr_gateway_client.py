"""Raw async HTTP client for IBKR Client Portal Web API / Gateway.

Communicates with the local gateway (e.g. IBeam at https://ibkr_gateway:5000 —
the Client Portal Gateway serves TLS with a self-signed certificate).

Fail-safe principles enforced here:
- No silent error swallowing.
- Retries are allowed for IDEMPOTENT READS ONLY (HTTP GET). Order-creating
  requests (POST) are sent EXACTLY ONCE: re-sending a POST that already
  reached IBKR can produce a duplicated LIVE order with real money (defect B1).
- Strictly NO automatic re-login attempts with user credentials inside code.
- A transport failure on an order POST is never reported as a rejection: it is
  reported as an UNDETERMINED outcome so it can be resolved by reconciliation.
"""

from __future__ import annotations

import logging
import ssl
from typing import Any

import httpx

from shared import config as shared_config

logger = logging.getLogger(__name__)

# Only idempotent reads may be retried. Any method that can create or mutate a
# broker order is sent exactly once (defect B1).
RETRYABLE_METHODS = frozenset({"GET"})

# Transient gateway/proxy statuses. For a GET they trigger a retry; for an
# order POST they mean "the request may already have reached IBKR".
TRANSIENT_GATEWAY_STATUSES = frozenset({502, 503, 504})

# HTTP statuses that mean "the gateway refused the request", so no live order
# was created. 408 (Request Timeout) and 429 (Too Many Requests) are excluded
# on purpose: they are ambiguous about whether IBKR saw the order.
_AMBIGUOUS_CLIENT_STATUSES = frozenset({408, 429})


class BrokerOrderNotSentError(Exception):
    """The order never left this process (connect-phase failure).

    Safe to report as a rejection: no live order can exist at the broker.
    """


class BrokerOrderRejectedError(Exception):
    """The gateway/broker explicitly refused the request. No live order exists."""

    def __init__(self, reason: str, *, detail: Any = None) -> None:
        self.reason = reason
        self.detail = detail
        super().__init__(reason)


class BrokerOrderUnknownOutcomeError(Exception):
    """The order POST was dispatched but its outcome is UNDETERMINED.

    NEVER convert this into a rejection and NEVER re-send the order: the order
    may already be live at IBKR. It must be resolved by querying order status
    (reconciliation), not by retrying.
    """

    def __init__(self, reason: str, *, detail: Any = None) -> None:
        self.reason = reason
        self.detail = detail
        super().__init__(reason)


class BrokerSessionExpiredError(Exception):
    """The IBKR broker session has expired or is unauthenticated (HTTP 401)."""

    def __init__(
        self,
        message: str = "IBKR session expired or unauthenticated",
        *,
        detail: Any = None,
    ) -> None:
        self.detail = detail
        super().__init__(message)


# Body keys that carry an explicit error/rejection message from IBKR even when
# the HTTP status is 200 (defect B2).
_ERROR_KEYS = ("error", "error_message", "errorMessage", "errorMsg", "err")

# Body values (case-insensitive) that mean the order was NOT accepted.
_REJECTION_TOKENS = (
    "rejected",
    "cancelled",
    "canceled",
    "inactive",
    "not accepted",
    "failed",
)

# Risk warning tokens in confirmation prompts that MUST cause rejection (defect B7)
_RISK_WARNING_TOKENS = (
    "margin",
    "insufficient",
    "deficit",
    "liquidation",
    "restricted",
    "violation",
    "pattern day trader",
    "pdt",
    "short sale",
    "hard to borrow",
    "buying power",
    "exceeds leverage",
    "borrowing",
    "unauthorized",
    "exceeds limit",
    "forbidden",
    "suspended",
    "not eligible",
)

# Known safe informational tokens that may be auto-confirmed (defect B7)
_SAFE_PROMPT_TOKENS = (
    "price cap",
    "precautionary",
    "fractional",
    "outside regular",
    "regular trading hours",
    "order will be routed",
    "order confirmation",
    "cross currency",
    "market order",
    "size",
    "non-guaranteed",
    "extended hours",
    "confirm",
    "acknowledge",
)

# Keys that may hold a real broker order identifier.
_ORDER_ID_KEYS = (
    "order_id",
    "orderId",
    "orderid",
    "id",
    "localOrderId",
    "local_order_id",
)

# Sentinel/placeholder values that must NEVER be accepted as an order ID.
_INVALID_ORDER_IDS = frozenset(
    {"", "none", "null", "0", "-1", "submitted", "unknown", "pending", "false", "true"}
)


def _parse_json_body(res: httpx.Response) -> Any:
    """Parse a JSON body, raising an UNKNOWN outcome if it is not parseable.

    A non-JSON body on an order POST is not evidence of success or rejection.
    """
    try:
        return res.json()
    except ValueError as exc:
        raise BrokerOrderUnknownOutcomeError(
            f"Broker response body is not valid JSON: {exc}",
            detail=res.text[:2000],
        ) from exc


def _iter_body_dicts(data: Any) -> list[dict[str, Any]]:
    """Flatten a broker body into the list of dicts it contains (one level deep)."""
    if isinstance(data, dict):
        dicts = [data]
        for key in ("orders", "order_status", "results", "data"):
            nested = data.get(key)
            if isinstance(nested, list):
                dicts.extend(item for item in nested if isinstance(item, dict))
            elif isinstance(nested, dict):
                dicts.append(nested)
        return dicts
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    return []


def _extract_reply_prompt_id(data: Any) -> str | None:
    """Return the IBKR confirmation-prompt ID if the body is a reply prompt."""
    if isinstance(data, list) and data:
        first = data[0]
        if isinstance(first, dict) and "id" in first and "message" in first:
            prompt_id = first.get("id")
            if prompt_id is not None and str(prompt_id).strip():
                return str(prompt_id)
    return None


def classify_reply_prompt(data: Any) -> tuple[bool, str]:
    """Classify an IBKR reply prompt as safe to confirm or dangerous/unknown (defect B7).

    Returns:
        (is_safe, reason): True if safe to auto-confirm, False if dangerous or unknown.
    """
    messages: list[str] = []
    if isinstance(data, list):
        for item in data:
            if isinstance(item, dict):
                msg = item.get("message") or item.get("text")
                if isinstance(msg, list):
                    messages.extend(str(m) for m in msg)
                elif msg is not None:
                    messages.append(str(msg))
    elif isinstance(data, dict):
        msg = data.get("message") or data.get("text")
        if isinstance(msg, list):
            messages.extend(str(m) for m in msg)
        elif msg is not None:
            messages.append(str(msg))

    if not messages:
        return False, "No prompt message text found in reply prompt"

    combined_text = " ".join(messages).lower()

    # 1. Check for dangerous risk warnings
    for token in _RISK_WARNING_TOKENS:
        if token in combined_text:
            return (
                False,
                f"Risk warning detected in prompt: '{token}' in '{combined_text[:200]}'",
            )

    # 2. Check for known safe tokens
    for token in _SAFE_PROMPT_TOKENS:
        if token in combined_text:
            return True, f"Known safe prompt matched: '{token}'"

    # 3. Unknown prompt -> fail safe reject
    return False, f"Unknown/unapproved prompt message: '{combined_text[:200]}'"


def _find_rejection(data: Any) -> str | None:
    """Return a rejection reason if the body signals an error/rejection.

    Defect B2: IBKR can answer HTTP 200 with an error or a rejected status
    inside the body. Such a response must never be reported as SUBMITTED.
    """
    if isinstance(data, str):
        lowered = data.lower()
        if any(token in lowered for token in _REJECTION_TOKENS) or "error" in lowered:
            return data[:500]
        return None

    for item in _iter_body_dicts(data):
        for key in _ERROR_KEYS:
            if key in item:
                value = item[key]
                if value not in (None, "", [], {}, False):
                    return f"{key}={value!r}"

        for status_key in ("order_status", "orderStatus", "status", "state"):
            raw_status = item.get(status_key)
            if isinstance(raw_status, str):
                lowered = raw_status.strip().lower()
                if any(token in lowered for token in _REJECTION_TOKENS):
                    return f"{status_key}={raw_status!r}"

        # IBKR warning/confirmation prompts sometimes carry a text list only.
        messages = item.get("message")
        if isinstance(messages, list):
            for msg in messages:
                if isinstance(msg, str) and any(
                    token in msg.lower() for token in _REJECTION_TOKENS
                ):
                    return f"message={msg[:300]!r}"
    return None


def _extract_order_id(data: Any) -> str | None:
    """Extract a real broker order ID, rejecting placeholders.

    Returns None when no verifiable identifier is present. The caller must then
    treat the outcome as UNKNOWN rather than inventing an ID such as
    "SUBMITTED" (defect B2).
    """
    for item in _iter_body_dicts(data):
        for key in _ORDER_ID_KEYS:
            if key not in item:
                continue
            value = item[key]
            if value is None or isinstance(value, bool):
                continue
            candidate = str(value).strip()
            if candidate.lower() in _INVALID_ORDER_IDS:
                continue
            return candidate
    return None


class IBKRGatewayClient:
    """Low-level client for IBKR Client Portal REST endpoints."""

    def __init__(
        self,
        base_url: str | None = None,
        timeout_seconds: float = 10.0,
        max_retries: int = 2,
    ) -> None:
        # SESSION 17 (F12-1): single configuration source (shared/config.py).
        # The IBeam Client Portal Gateway serves HTTPS with a self-signed
        # auto-generated certificate — the previous http:// default could
        # never work against the real image.
        self.base_url = (base_url or shared_config.IBKR_GATEWAY_URL).rstrip("/")
        if not self.base_url.startswith("https://"):
            # Wrong scheme is a deployment defect (F12-1): make it loudly
            # detectable in logs instead of failing later with an opaque
            # transport error.
            logger.error(
                f"IBKR Gateway base_url '{self.base_url}' does not use HTTPS. "
                "The IBeam Client Portal Gateway serves TLS only; http:// will fail."
            )
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        # TLS trust (SESSION 17 / F12-1), resolved from shared/config.py:
        #   - IBKR_GATEWAY_CA_BUNDLE set  -> verify against that CA bundle
        #     (production mode with proprietary IBeam certificates).
        #   - IBKR_GATEWAY_VERIFY_SSL=1   -> full verification (secure default).
        #   - IBKR_GATEWAY_VERIFY_SSL=0   -> dev-only opt-out, scoped to this
        #     client only (never a global insecure mode).
        ca_bundle = shared_config.IBKR_GATEWAY_CA_BUNDLE
        if ca_bundle:
            self._verify_ssl: bool | str = ca_bundle
        else:
            self._verify_ssl = shared_config.IBKR_GATEWAY_VERIFY_SSL

    def _get_client(self) -> httpx.AsyncClient:
        """Create an AsyncClient instance with configured timeout and SSL verification."""
        verify: bool | ssl.SSLContext = self._verify_ssl
        if isinstance(self._verify_ssl, str):
            # F17-2: httpx >=0.28 deprecates `verify=<cafile path>` (emits a
            # DeprecationWarning on every request). Build a real SSLContext once
            # so the CA bundle keeps full effect — system roots + the
            # proprietary IBeam CA — without the warning.
            verify = ssl.create_default_context(cafile=self._verify_ssl)
        return httpx.AsyncClient(
            base_url=self.base_url,
            timeout=httpx.Timeout(self.timeout_seconds),
            verify=verify,
        )

    async def check_session_alive(self) -> dict[str, Any]:
        """Check session status with IBKR Gateway.

        Calls GET /v1/api/iserver/auth/status.

        Returns:
            Dict containing:
                - "status": "active" | "expired" | "disconnected" | "unknown"
                - "authenticated": bool
                - "connected": bool
                - "raw": raw response dict or error details
        """
        url = "/v1/api/iserver/auth/status"
        try:
            async with self._get_client() as client:
                res = await client.get(url)
                if res.status_code == 200:
                    data = res.json()
                    is_auth = bool(data.get("authenticated", False))
                    is_conn = bool(data.get("connected", False))
                    if is_auth and is_conn:
                        status_str = "active"
                    elif is_auth and not is_conn:
                        status_str = "disconnected"
                    else:
                        status_str = "expired"

                    return {
                        "status": status_str,
                        "authenticated": is_auth,
                        "connected": is_conn,
                        "raw": data,
                    }
                else:
                    return {
                        "status": "unknown",
                        "authenticated": False,
                        "connected": False,
                        "raw": {"status_code": res.status_code, "text": res.text},
                    }
        except httpx.TimeoutException as exc:
            logger.warning(f"Timeout checking IBKR Gateway session: {exc}")
            return {
                "status": "unknown",
                "authenticated": False,
                "connected": False,
                "error": f"Timeout: {exc}",
            }
        except httpx.RequestError as exc:
            logger.warning(f"Connection error checking IBKR Gateway session: {exc}")
            return {
                "status": "disconnected",
                "authenticated": False,
                "connected": False,
                "error": f"RequestError: {exc}",
            }
        except Exception as exc:
            logger.error(
                f"Unexpected error checking IBKR session: {exc}", exc_info=True
            )
            raise

    async def _request_with_retry(
        self,
        method: str,
        path: str,
        json_data: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> httpx.Response:
        """Execute an HTTP request, retrying ONLY idempotent reads.

        Retry policy (defect B1):
            - GET: limited retry on transient 502/503/504 and transport errors.
            - Any other method (POST/DELETE/PUT): sent EXACTLY ONCE. A retry on
              an order-creating request can duplicate a live order.

        Raises:
            httpx.TimeoutException: On request timeout.
            httpx.RequestError: On connection issues.
            httpx.HTTPStatusError: On HTTP error status.
        """
        method_upper = method.upper()
        retries_allowed = self.max_retries if method_upper in RETRYABLE_METHODS else 0
        if method_upper not in RETRYABLE_METHODS and self.max_retries:
            logger.debug(
                f"Retry disabled for non-idempotent {method_upper} {path} "
                "(exactly-once delivery enforced)"
            )

        async with self._get_client() as client:
            last_exc: Exception | None = None
            for attempt in range(1 + retries_allowed):
                try:
                    res = await client.request(
                        method_upper, path, json=json_data, params=params
                    )
                    # Retry transient proxy errors on idempotent reads only.
                    if (
                        res.status_code in TRANSIENT_GATEWAY_STATUSES
                        and attempt < retries_allowed
                    ):
                        logger.warning(
                            f"IBKR Gateway returned HTTP {res.status_code} on {path}, "
                            f"retrying attempt {attempt + 1}/{retries_allowed}"
                        )
                        continue
                    res.raise_for_status()
                    return res
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code == 401:
                        logger.error(
                            f"IBKR Gateway session expired / unauthorized (401) on {method_upper} {path}"
                        )
                        raise BrokerSessionExpiredError(
                            f"IBKR session expired (HTTP 401) on {method_upper} {path}",
                            detail=exc.response.text,
                        ) from exc
                    logger.error(
                        f"IBKR Gateway HTTP {exc.response.status_code} error on "
                        f"{method_upper} {path}: {exc.response.text}"
                    )
                    raise
                except (httpx.TimeoutException, httpx.RequestError) as exc:
                    logger.warning(
                        f"IBKR Gateway request error on {method_upper} {path} "
                        f"(attempt {attempt + 1}): {exc}"
                    )
                    last_exc = exc
                    if attempt >= retries_allowed:
                        raise

            if last_exc:
                raise last_exc
            raise httpx.RequestError("Request failed without response")

    async def _send_order_request_once(
        self,
        path: str,
        json_data: dict[str, Any],
    ) -> httpx.Response:
        """Dispatch an order-creating POST EXACTLY ONCE and classify failures.

        This method never retries. Failures are mapped to three distinct
        outcomes so no caller can confuse "never sent" with "unknown":

            - BrokerOrderNotSentError: connect-phase failure, no order exists.
            - BrokerOrderUnknownOutcomeError: request was dispatched but the result
              is undetermined (timeout, read/write error, transient 5xx).
            - BrokerOrderRejectedError: the gateway explicitly refused the request.
        """
        async with self._get_client() as client:
            try:
                res = await client.request("POST", path, json=json_data)
            except httpx.ConnectError as exc:
                # Connection was never established -> the order never left us.
                logger.error(f"IBKR Gateway unreachable on POST {path}: {exc}")
                raise BrokerOrderNotSentError(f"ConnectError: {exc}") from exc
            except httpx.ConnectTimeout as exc:
                logger.error(f"IBKR Gateway connect timeout on POST {path}: {exc}")
                raise BrokerOrderNotSentError(f"ConnectTimeout: {exc}") from exc
            except httpx.TimeoutException as exc:
                # Read/write/pool timeout AFTER dispatch: outcome unknown.
                # NEVER retry and NEVER treat as a rejection (defect B1/M1).
                logger.error(
                    f"IBKR Gateway timeout after dispatching POST {path} — "
                    f"outcome UNKNOWN, no retry: {exc}"
                )
                raise BrokerOrderUnknownOutcomeError(
                    f"Timeout after dispatch: {exc}"
                ) from exc
            except httpx.RequestError as exc:
                logger.error(
                    f"IBKR Gateway transport error on POST {path} — outcome UNKNOWN: {exc}"
                )
                raise BrokerOrderUnknownOutcomeError(f"RequestError: {exc}") from exc

            status = res.status_code
            if status == 401:
                logger.error(f"IBKR Gateway session expired / 401 on POST {path}")
                raise BrokerSessionExpiredError(
                    f"IBKR session expired (HTTP 401) on POST {path}", detail=res.text
                )
            if status in TRANSIENT_GATEWAY_STATUSES:
                # The proxy failed, but the request may already have reached
                # IBKR. Exactly-once: no retry, outcome undetermined.
                logger.error(
                    f"IBKR Gateway returned HTTP {status} on POST {path} — "
                    "outcome UNKNOWN, no retry issued"
                )
                raise BrokerOrderUnknownOutcomeError(
                    f"Gateway HTTP {status}",
                    detail=res.text,
                )
            if status in _AMBIGUOUS_CLIENT_STATUSES:
                logger.error(
                    f"IBKR Gateway returned ambiguous HTTP {status} on POST {path} — "
                    "outcome UNKNOWN"
                )
                raise BrokerOrderUnknownOutcomeError(
                    f"Gateway HTTP {status}",
                    detail=res.text,
                )
            if status >= 400:
                logger.error(
                    f"IBKR Gateway rejected POST {path} with HTTP {status}: {res.text}"
                )
                raise BrokerOrderRejectedError(
                    f"Gateway HTTP {status}", detail=res.text
                )
            if status >= 300:
                # A redirect on an order POST is not a success signal.
                raise BrokerOrderUnknownOutcomeError(
                    f"Unexpected redirect HTTP {status}", detail=res.text
                )
            return res

    async def get_accounts(self) -> list[dict[str, Any]]:
        """Get list of accounts from IBKR Client Portal API.

        Returns:
            List of account objects from GET /v1/api/portfolio/accounts.
        """
        res = await self._request_with_retry("GET", "/v1/api/portfolio/accounts")
        data = res.json()
        if isinstance(data, list):
            return data
        elif isinstance(data, dict) and "accounts" in data:
            return data["accounts"]
        return [data] if data else []

    async def get_account_summary(self, account_id: str) -> dict[str, Any]:
        """Get account summary/balance for given account ID.

        Calls GET /v1/api/portfolio/{account_id}/summary.
        """
        path = f"/v1/api/portfolio/{account_id}/summary"
        res = await self._request_with_retry("GET", path)
        return res.json()

    async def get_positions(
        self,
        account_id: str,
        page: int | None = None,
        max_pages: int = 20,
    ) -> list[dict[str, Any]]:
        """Get open positions for given account ID (defect B9).

        If page is specified (int), calls GET /v1/api/portfolio/{account_id}/positions/{page}.
        If page is None (default), fetches and aggregates all pages.
        """
        if page is not None:
            path = f"/v1/api/portfolio/{account_id}/positions/{page}"
            res = await self._request_with_retry("GET", path)
            data = res.json()
            if isinstance(data, list):
                return data
            return []

        all_positions: list[dict[str, Any]] = []
        for p in range(max_pages):
            path = f"/v1/api/portfolio/{account_id}/positions/{p}"
            res = await self._request_with_retry("GET", path)
            data = res.json()
            if not isinstance(data, list) or not data:
                break
            all_positions.extend(data)
            if len(data) < 30:
                break
        return all_positions

    async def get_all_positions(
        self, account_id: str, max_pages: int = 20
    ) -> list[dict[str, Any]]:
        """Get all open positions across all pages for given account ID (defect B9)."""
        return await self.get_positions(account_id, page=None, max_pages=max_pages)

    async def place_order(
        self, account_id: str, orders_payload: dict[str, Any]
    ) -> dict[str, Any]:
        """Place an order with IBKR, EXACTLY ONCE, with full body validation.

        Calls POST /v1/api/iserver/account/{account_id}/orders.

        Body structure example:
        {
            "orders": [
                {
                    "conid": 265598,
                    "orderType": "MKT",
                    "price": 0.0,
                    "side": "BUY",
                    "quantity": 1,
                    "tif": "DAY",
                    "cOID": "mats-<uuid>"
                }
            ]
        }

        Returns:
            {"status": "submitted", "order_id": "<real id>", "raw": <body>,
             "reply_confirmed": bool}

        Raises:
            BrokerOrderNotSentError: connection never established, no live order.
            BrokerOrderRejectedError: IBKR explicitly refused the order (defect B2 —
                including HTTP 200 with an error/rejection inside the body, or B7 prompt rejection).
            BrokerOrderUnknownOutcomeError: dispatched but undetermined (never retry,
                never report as a rejection).
        """
        path = f"/v1/api/iserver/account/{account_id}/orders"
        res = await self._send_order_request_once(path, orders_payload)
        data = _parse_json_body(res)
        reply_confirmed = False

        # IBKR may answer with a confirmation reply prompt, e.g.
        # [{"id": "...", "message": ["..."]}].
        # Defect B7: Classify prompt first. Unknown prompts and risk warnings are rejected.
        prompt_id = _extract_reply_prompt_id(data)
        if prompt_id is not None:
            is_safe, prompt_reason = classify_reply_prompt(data)
            if not is_safe:
                logger.error(
                    f"IBKR reply prompt {prompt_id} rejected by safety policy: {prompt_reason}"
                )
                raise BrokerOrderRejectedError(
                    f"Broker prompt rejected by safety policy: {prompt_reason}",
                    detail=data,
                )

            logger.info(
                f"IBKR returned approved reply prompt ID {prompt_id} ({prompt_reason}), "
                "sending confirmation reply..."
            )
            reply_path = f"/v1/api/iserver/reply/{prompt_id}"
            reply_res = await self._send_order_request_once(
                reply_path, {"confirmed": True}
            )
            data = _parse_json_body(reply_res)
            reply_confirmed = True

        # Defect B2: HTTP 200 is NOT proof of acceptance. Inspect the body.
        rejection = _find_rejection(data)
        if rejection is not None:
            logger.error(
                f"IBKR rejected the order inside a successful HTTP response: {rejection}"
            )
            raise BrokerOrderRejectedError(
                f"Broker rejected order: {rejection}", detail=data
            )

        order_id = _extract_order_id(data)
        if not order_id:
            # No verifiable broker order ID: we must NOT claim success and we
            # must NOT claim rejection either. The order may exist at IBKR.
            logger.error(
                "IBKR response contained no usable order ID — outcome UNKNOWN "
                f"(body={data!r})"
            )
            raise BrokerOrderUnknownOutcomeError(
                "Broker response contained no order ID", detail=data
            )

        return {
            "status": "submitted",
            "order_id": order_id,
            "reply_confirmed": reply_confirmed,
            "raw": data,
        }

    async def cancel_order(
        self, account_id: str, customer_order_id: str
    ) -> dict[str, Any]:
        """Cancel an order with IBKR.

        Calls DELETE /v1/api/iserver/account/{account_id}/order/{customer_order_id}.
        """
        path = f"/v1/api/iserver/account/{account_id}/order/{customer_order_id}"
        res = await self._request_with_retry("DELETE", path)
        return res.json()

    async def get_order_status(self, order_id: str) -> dict[str, Any]:
        """Get status of an order.

        Calls GET /v1/api/iserver/account/order/status/{order_id}.
        """
        path = f"/v1/api/iserver/account/order/status/{order_id}"
        res = await self._request_with_retry("GET", path)
        return res.json()

    async def get_open_orders(self, account_id: str) -> Any:
        """Fetch the account's open orders.

        Calls GET /v1/api/iserver/account/{account_id}/orders.
        Used by reconciliation to find evidence of an order whose outcome was
        UNDETERMINED at submission time (the only admissible proof that a
        SUBMIT_UNKNOWN order exists is the broker echoing back our cOID).
        """
        path = f"/v1/api/iserver/account/{account_id}/orders"
        res = await self._request_with_retry("GET", path)
        return res.json()
