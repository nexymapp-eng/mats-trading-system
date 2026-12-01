"""The SimGateway placeholder — the broker-shaped drill double (P0-15).

The plan mandates this session's failure drill run "محاكاة وسيط عبر
SimGateway placeholder" (simulated broker via a SimGateway placeholder).
This module is exactly that: the EARLY fort of the C7 boundary — the
abstract broker interface itself is session P2-1's deliverable (the
``BrokerGateway`` Protocol plus its real-gateway implementation), so this
double exposes only the two verbs the EOD machine needs (cancel pending,
sell every position) and is structurally incapable of network I/O: no
network clients, no driver imports (grep-verifiable).

Why a placeholder and not the real gateway: importing the broker driver
before P2 would put a network-capable client inside the kernel's decision
envelope (prohibited), and a fake would have to pretend a protocol that
P2-1 hasn't defined yet (H4: no artifacts outside the session's
deliverables). P2-1 owns replacing every usage of this double with the
real :class:`BrokerGateway` implementation — documented in
``docs/code-inventory.md`` (FIX-C3 row).

Structure: a mutable drill double recording every action for the drill
report, with an explicit ``fail_next_poll`` switch the drill uses to
simulate a broker outage (the session's "poll-failure" scenario).
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ["SimGateway"]


@dataclass
class SimGateway:
    """The EOD-drill double: cancel + sell verbs, recorded actions, zero I/O.

    Args:
        open_positions: The positions the simulated broker reports open
            (``core.monitors.eod_flatten.EodPosition``-shaped: ``symbol``
            + positive ``qty``).
        pending_orders: Count of simulated pending orders a cancel clears.
        fail_next_poll: When set, the next positions read raises
            ``RuntimeError`` (drives the poll-failure scenarios).
    """

    open_positions: list[Any] = field(default_factory=list)
    pending_orders: int = 0
    fail_next_poll: bool = False
    reject_sells: bool = False
    sells: list[tuple[str, float]] = field(default_factory=list)
    cancelled_pending: int = 0
    actions: list[str] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def list_positions(self) -> Sequence[Any]:
        """The broker positions read (raises once when the drill says so)."""
        with self._lock:
            if self.fail_next_poll:
                self.fail_next_poll = False
                raise RuntimeError("SimGateway drill: simulated positions outage")
            return tuple(self.open_positions)

    def cancel_pending_orders(self) -> int:
        """Cancel every pending order (§7.6 FLATTEN_ISSUED action, part 1)."""
        with self._lock:
            cancelled = self.pending_orders
            self.pending_orders = 0
            self.cancelled_pending += cancelled
            self.actions.append(f"cancel_pending:{cancelled}")
            return cancelled

    def place_market_sell(self, symbol: str, qty: float) -> Any:
        """Sell ``qty`` of ``symbol`` at market (§7.6 FLATTEN_ISSUED, part 2)."""
        if self.reject_sells:
            # Drill hook: simulate a broker that rejects every sell (the
            # G0-7 failure drill's flatten-failure scenario).
            raise RuntimeError("SimGateway drill: simulated sell rejection")
        if qty <= 0:
            # Decision: refuse — a zero/negative sell is a malformed
            # flatten action, and the drill double must not bless it.
            raise ValueError(f"SimGateway drill: non-positive sell qty {qty!r}")
        with self._lock:
            self.open_positions = [
                position
                for position in self.open_positions
                if position.symbol != symbol
            ]
            self.sells.append((symbol, qty))
            self.actions.append(f"sell:{symbol}:{qty}")
            return {"symbol": symbol, "qty": qty, "status": "filled"}

    def acknowledge_failure(self) -> None:
        """Drill hook: the EOD machine classified the simulated failure."""
        self.actions.append("failure_acknowledged")
