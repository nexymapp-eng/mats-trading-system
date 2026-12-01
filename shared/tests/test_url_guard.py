"""Unit tests for shared.url_guard (PRE-1-F1 SSRF protections)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from shared.url_guard import (
    UnsafeURLError,
    _ensure_resolved_safe,
    hosts_of,
    safe_url,
    safe_urlopen,
    validate_market_symbol,
)

_BINANCE = frozenset({"api.binance.com"})


# ---------------------------------------------------------------------------
# validate_market_symbol
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("symbol", ["BTCUSDT", "2222.SR", "ETH-USDT", "ETH_BTC"])
def test_validate_market_symbol_accepts_known_shapes(symbol: str) -> None:
    assert validate_market_symbol(symbol) == symbol


@pytest.mark.parametrize(
    "symbol",
    ["", "A", "BTC&USDT", "BTC USDT", "BTC=USDT", "a%0d%0a", "..", "BTC/USDT"],
)
def test_validate_market_symbol_rejects_injection_shapes(symbol: str) -> None:
    with pytest.raises(UnsafeURLError):
        validate_market_symbol(symbol)


# ---------------------------------------------------------------------------
# safe_url — scheme / allowlist / credentials / port
# ---------------------------------------------------------------------------


def test_safe_url_accepts_allowlisted_https_host() -> None:
    url = "https://api.binance.com/api/v3/ticker/price?symbol=BTCUSDT"
    assert safe_url(url, _BINANCE) == url


def test_safe_url_rejects_non_https_scheme() -> None:
    with pytest.raises(UnsafeURLError, match="scheme"):
        safe_url("http://api.binance.com/api/v3/ticker", _BINANCE)


def test_safe_url_rejects_host_outside_allowlist() -> None:
    with pytest.raises(UnsafeURLError, match="allowlist"):
        safe_url("https://evil.example.com/steal", _BINANCE)


def test_safe_url_rejects_embedded_credentials() -> None:
    with pytest.raises(UnsafeURLError, match="credentials"):
        safe_url("https://user:pass@api.binance.com/x", _BINANCE)


def test_safe_url_rejects_non_443_port() -> None:
    with pytest.raises(UnsafeURLError, match="port"):
        safe_url("https://api.binance.com:8443/x", _BINANCE)


def test_safe_url_accepts_explicit_443_port() -> None:
    assert safe_url("https://api.binance.com:443/x", _BINANCE)


# ---------------------------------------------------------------------------
# DNS resolution guard (rebinding / internal-network targets)
# ---------------------------------------------------------------------------


def _addrinfo(ip: str) -> list[tuple[int, int, int, str, tuple[str, int]]]:
    return [(2, 1, 6, "", (ip, 443))]


def test_resolution_rejects_private_address() -> None:
    with (
        patch(
            "shared.url_guard.socket.getaddrinfo",
            return_value=_addrinfo("192.168.1.10"),
        ),
        pytest.raises(UnsafeURLError, match="forbidden internal"),
    ):
        _ensure_resolved_safe("https://api.binance.com/x")


def test_resolution_rejects_metadata_address() -> None:
    with (
        patch(
            "shared.url_guard.socket.getaddrinfo",
            return_value=_addrinfo("169.254.169.254"),
        ),
        pytest.raises(UnsafeURLError, match="forbidden internal"),
    ):
        _ensure_resolved_safe("https://api.binance.com/x")


def test_resolution_rejects_dns_failure() -> None:
    with (
        patch(
            "shared.url_guard.socket.getaddrinfo",
            side_effect=OSError("resolution failed"),
        ),
        pytest.raises(UnsafeURLError, match="DNS resolution failed"),
    ):
        _ensure_resolved_safe("https://api.binance.com/x")


def test_resolution_accepts_public_address() -> None:
    with patch(
        "shared.url_guard.socket.getaddrinfo",
        return_value=_addrinfo("52.94.236.248"),
    ):
        _ensure_resolved_safe("https://api.binance.com/x")


# ---------------------------------------------------------------------------
# safe_urlopen — end-to-end with mocked transport
# ---------------------------------------------------------------------------


def test_safe_urlopen_yields_response_and_closes_it() -> None:
    fake_resp = MagicMock()
    fake_opener = MagicMock()
    fake_opener.open.return_value = fake_resp

    with (
        patch(
            "shared.url_guard.socket.getaddrinfo",
            return_value=_addrinfo("52.94.236.248"),
        ),
        patch("shared.url_guard.urllib.request.build_opener", return_value=fake_opener),
        safe_urlopen("https://api.binance.com/x", _BINANCE, timeout=5) as resp,
    ):
        assert resp is fake_resp

    fake_opener.open.assert_called_once()
    fake_resp.close.assert_called_once()


def test_safe_urlopen_rejects_before_any_network_call() -> None:
    opener_mock = MagicMock()

    with (
        patch("shared.url_guard.urllib.request.build_opener", return_value=opener_mock),
        pytest.raises(UnsafeURLError, match="allowlist"),
        safe_urlopen("https://evil.example.com/x", _BINANCE, timeout=5),
    ):
        pass

    opener_mock.open.assert_not_called()


def test_safe_urlopen_rejects_internal_resolution_before_connect() -> None:
    opener_mock = MagicMock()
    with (
        patch(
            "shared.url_guard.socket.getaddrinfo",
            return_value=_addrinfo("10.0.0.5"),
        ),
        patch("shared.url_guard.urllib.request.build_opener", return_value=opener_mock),
        pytest.raises(UnsafeURLError, match="forbidden internal"),
        safe_urlopen("https://api.binance.com/x", _BINANCE, timeout=5),
    ):
        pass

    opener_mock.open.assert_not_called()


def test_redirect_handler_rejects_every_redirect() -> None:
    from shared.url_guard import _NoRedirectHandler

    handler = _NoRedirectHandler()
    with pytest.raises(UnsafeURLError, match="redirect"):
        handler.redirect_request(
            MagicMock(),
            MagicMock(),
            302,
            "Found",
            {},
            "http://169.254.169.254/latest/meta-data",
        )


# ---------------------------------------------------------------------------
# hosts_of
# ---------------------------------------------------------------------------


def test_hosts_of_extracts_base_url_host() -> None:
    assert hosts_of("https://api.sahmk.sa/v1") == frozenset({"api.sahmk.sa"})


def test_hosts_of_rejects_hostless_base_url() -> None:
    with pytest.raises(UnsafeURLError, match="no hostname"):
        hosts_of("not-a-url")
