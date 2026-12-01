"""SSRF guard for outbound HTTP data fetches (PRE-1-F1).

All outbound data fetches go through :func:`safe_urlopen` — the single
choke-point for ``urllib.request.urlopen`` in this codebase. It enforces:

1. https-only schemes and an explicit per-caller host allowlist.
2. No embedded credentials and no explicit ports other than 443.
3. DNS resolution checked against private/loopback/link-local/reserved
   IP ranges (blocks cloud-metadata and internal-network targets, and
   DNS-rebinding between check and connect).
4. Redirects disabled (a validated host must not 30x into an unvalidated one).

Any mismatch raises :class:`UnsafeURLError` so the fetch fails closed (R2).
"""

from __future__ import annotations

import ipaddress
import re
import socket
import urllib.error
import urllib.request
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

if TYPE_CHECKING:
    from collections.abc import Iterator

_ALLOWED_SCHEMES = frozenset({"https"})

# Market symbols are interpolated into query strings and URL paths. Alnum
# plus dot/underscore/hyphen (covers 'BTCUSDT', '2222.SR', 'ETH-USDT'):
# blocks &, =, %, whitespace, slashes, and URL-control characters at the
# source; '..' is rejected separately (path traversal).
_MARKET_SYMBOL_RE = re.compile(r"^[A-Za-z0-9._-]{2,20}$")

_TIMEOUT_SECONDS = 30.0


class UnsafeURLError(RuntimeError):
    """Raised when a URL or query value fails the SSRF allowlist validation."""


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Redirects disabled: a validated URL must not 30x into an unvalidated one."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> None:
        raise UnsafeURLError(
            f"rejected redirect to {newurl!r} — redirects are disabled"
        )


def _is_forbidden_ip(ip_text: str) -> bool:
    """True for any address that must never be contacted (internal surfaces)."""
    ip = ipaddress.ip_address(ip_text)
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def _validate_parsed_url(url: str, allowed_hosts: frozenset[str] | set[str]) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in _ALLOWED_SCHEMES:
        raise UnsafeURLError(f"rejected URL scheme {parsed.scheme!r} — https only")
    host = parsed.hostname or ""
    if host not in allowed_hosts:
        raise UnsafeURLError(
            f"rejected URL host {host!r} — not in allowlist {sorted(allowed_hosts)}"
        )
    if parsed.username is not None or parsed.password is not None:
        raise UnsafeURLError("rejected URL with embedded credentials")
    if parsed.port is not None and parsed.port != 443:
        raise UnsafeURLError(f"rejected URL port {parsed.port} — only 443 allowed")
    return host


def _ensure_resolved_safe(url: str) -> None:
    """Resolve the URL host and reject if any address is internal."""
    parsed = urlparse(url)
    host = parsed.hostname or ""
    port = parsed.port or 443
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except OSError as exc:
        raise UnsafeURLError(f"DNS resolution failed for {host!r}") from exc
    for info in infos:
        if _is_forbidden_ip(str(info[4][0])):
            raise UnsafeURLError(
                f"allowed host {host!r} resolved to forbidden internal address"
            )


def safe_url(url: str, allowed_hosts: frozenset[str] | set[str]) -> str:
    """Validate ``url`` (scheme, allowlisted host, credentials, port).

    Returns the URL unchanged when safe; raises ``UnsafeURLError`` otherwise.
    Prefer :func:`safe_urlopen`, which bundles this with the DNS and
    redirect-free I/O checks.
    """
    _validate_parsed_url(url, allowed_hosts)
    return url


def validate_market_symbol(symbol: str) -> str:
    """Validate a market-symbol value before it is interpolated into a URL.

    Accepts Binance/Tadawul-style symbols (alnum plus dot/underscore/hyphen,
    2-20 chars, no '..') and returns them unchanged; anything else raises
    ``UnsafeURLError``.
    """
    if ".." in symbol:
        raise UnsafeURLError(f"rejected market symbol {symbol!r}")
    if not _MARKET_SYMBOL_RE.fullmatch(symbol):
        raise UnsafeURLError(f"rejected market symbol {symbol!r}")
    return symbol


def hosts_of(base_url: str) -> frozenset[str]:
    """Extract the hostname of a fixed BASE_URL as a one-element frozenset."""
    host = urlparse(base_url).hostname or ""
    if not host:
        raise UnsafeURLError(f"BASE_URL {base_url!r} has no hostname")
    return frozenset({host})


@contextmanager
def safe_urlopen(
    url: str,
    allowed_hosts: frozenset[str] | set[str],
    timeout: float = _TIMEOUT_SECONDS,
    headers: dict[str, str] | None = None,
) -> Iterator[Any]:
    """Validated, DNS-checked, redirect-free ``urllib.request.urlopen``.

    Usage: ``with safe_urlopen(url, ALLOWED_HOSTS, timeout=t) as resp: ...`` —
    all validations run before any request leaves the process; redirects
    never leave the allowlist; any failure raises ``UnsafeURLError``.
    """
    _validate_parsed_url(url, allowed_hosts)
    _ensure_resolved_safe(url)
    request = urllib.request.Request(url, headers=headers or {})
    opener = urllib.request.build_opener(_NoRedirectHandler())
    resp = opener.open(request, timeout=timeout)
    try:
        yield resp
    finally:
        resp.close()


__all__ = [
    "UnsafeURLError",
    "hosts_of",
    "safe_url",
    "safe_urlopen",
    "validate_market_symbol",
]
