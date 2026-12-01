"""Risk management enforcement for the Orchestrator agent.

Implements Constitution Principle VI (Codified Risk Management).
All risk parameters are read from shared/risk_constants.py — no magic numbers.

Key checks:
- Position size ≤ 2% of current_balance
- Concurrent positions: capital-based (deployed < MAX_OPEN_POSITIONS_CAPITAL)
- Stop-loss mandatory on every trade
- Circuit breaker: daily loss ≥ 10% of initial_capital
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from shared.config import INITIAL_CAPITAL
from shared.logger import log, system_alert
from shared.logger import log as db_log
from shared.models import RiskCheckResult
from shared.optimistic_lock import OptimisticLockError, optimistic_update_with_retry
from shared.portfolio import get_active_portfolio
from shared.risk_constants import (
    ATR_STOP_LOSS_MULTIPLIER,
    ATR_TAKE_PROFIT_MULTIPLIER,
    CRYPTO_QUANTITY_PRECISION,
    DAILY_LOSS_CIRCUIT_BREAKER_PCT,
    DEFAULT_ATR_FALLBACK_PCT,
    MAX_CONCURRENT_POSITIONS,
    MAX_OPEN_POSITIONS_CAPITAL,
    MAX_POSITION_SIZE_PCT,
    MIN_CAPITAL_TO_DEPLOY,
)
from shared.supabase_client import get_supabase_client
from shared.utils import safe_decimal

if TYPE_CHECKING:
    from agents.orchestrator.telegram_bot import TelegramNotifier


class RiskManager:
    """Enforces all risk management rules before trade execution.

    All methods query the database for current state — no local state caching.
    Thread-safe for concurrent workflow executions.
    """

    def __init__(self, telegram_notifier: TelegramNotifier | None = None) -> None:
        """Initialize the RiskManager.

        Args:
            telegram_notifier: Optional Telegram notifier for circuit breaker alerts.
        """
        self._telegram = telegram_notifier

    async def check_position_size(
        self,
        entry_price: Decimal,
        asset_type: str,
        proposed_quantity: Decimal | None = None,
    ) -> tuple[bool, str, Decimal]:
        """Check if position size is within limits.

        Position size cap = current_balance * MAX_POSITION_SIZE_PCT (2%).
        Quantity = position_size_usd / entry_price.

        When ``proposed_quantity`` is supplied (e.g. a manual trade where the
        operator passed an explicit quantity), the resulting notional is
        verified against the 2% cap. When it is ``None`` (auto-sizing path),
        the cap is returned for the caller to size against — nothing is
        silently approved.

        Args:
            entry_price: Current price of the asset
            asset_type: 'crypto' or 'stock'
            proposed_quantity: Explicit quantity to validate, if any.

        Returns:
            Tuple of (ok, rejection_reason, position_size_usd)
        """
        try:
            client = get_supabase_client()

            # Get current balance (NOT total_equity per research.md Decision 5)
            portfolio = get_active_portfolio(client, "current_balance")

            if not portfolio:
                return False, "active portfolio not found", Decimal("0")

            current_balance = Decimal(str(portfolio["current_balance"]))

            # Calculate max position size
            position_size_usd = current_balance * Decimal(str(MAX_POSITION_SIZE_PCT))

            # Explicit quantity → verify the proposed notional against the cap.
            if proposed_quantity is not None and proposed_quantity > 0:
                proposed_value_usd = proposed_quantity * entry_price
                if proposed_value_usd > position_size_usd:
                    reason = (
                        f"position size ${proposed_value_usd:.2f} exceeds max "
                        f"${position_size_usd:.2f} "
                        f"({MAX_POSITION_SIZE_PCT * 100}% of balance)"
                    )
                    db_log(
                        "warning",
                        "orchestrator.risk",
                        f"Position size REJECTED: {reason}",
                    )
                    return False, reason, position_size_usd

            db_log(
                "debug",
                "orchestrator.risk",
                f"Position size check: balance=${current_balance}, "
                f"max_size=${position_size_usd} ({MAX_POSITION_SIZE_PCT * 100}%)",
            )

            return True, "", position_size_usd

        except Exception as e:
            db_log("error", "orchestrator.risk", f"Error checking position size: {e}")
            return False, f"error checking position size: {e}", Decimal("0")

    async def check_capital_limit(
        self,
        proposed_quantity: Decimal,
        entry_price: Decimal,
        portfolio_row: dict | None = None,
    ) -> tuple[bool, Decimal, str]:
        """Check if proposed trade fits within capital limit.

        ``portfolio_row`` is an optional already-fetched active-portfolio row;
        when provided it avoids a second get_active_portfolio round-trip in
        the workflow (performance fix, section 5). When omitted, the row is
        fetched here as before.

        Returns:
            Tuple of (allowed: bool, adjusted_quantity: Decimal, reason: str)
        """
        try:
            client = get_supabase_client()

            # 2a. Fetch portfolio to get portfolio_id and current balance (defect S2)
            portfolio = (
                portfolio_row
                if portfolio_row is not None
                else get_active_portfolio(
                    client, "id, current_balance, initial_capital"
                )
            )
            if not portfolio:
                reason = "portfolio unavailable — failing closed"
                db_log("error", "orchestrator.risk", reason)
                return (False, Decimal("0"), reason)
            portfolio_id = portfolio.get("id")
            actual_balance = safe_decimal(portfolio.get("current_balance"))

            # 1. Get total capital currently in open positions filtered by portfolio_id.
            #    Use remaining_quantity (post partial closes), falling back to
            #    quantity for legacy rows where it is NULL.
            q = (
                client.table("trades")
                .select("entry_price, quantity, remaining_quantity")
                .eq("status", "open")
            )
            if portfolio_id:
                q = q.eq("portfolio_id", str(portfolio_id))
            result = q.execute()

            deployed_capital = Decimal("0")
            for trade in result.data or []:
                remaining = trade.get("remaining_quantity")
                effective_qty = (
                    remaining if remaining is not None else trade.get("quantity")
                )
                trade_value = safe_decimal(trade.get("entry_price")) * safe_decimal(
                    effective_qty
                )
                deployed_capital += trade_value

            # 2. Calculate proposed trade value
            proposed_value = proposed_quantity * entry_price

            # 3. Calculate available capital — bounded by BOTH the configured
            #    strategy cap AND the actual free balance (the strategy cap
            #    alone does not prove the account can fund the trade).

            max_capital = Decimal(str(MAX_OPEN_POSITIONS_CAPITAL))
            min_deploy = Decimal(str(MIN_CAPITAL_TO_DEPLOY))
            available_capital = min(max_capital - deployed_capital, actual_balance)

            # 4. Check if we can open trade at all
            if available_capital < min_deploy:
                reason = (
                    f"Capital limit reached: ${deployed_capital:.2f} of "
                    f"${max_capital} deployed. "
                    f"Available: ${available_capital:.2f}"
                )
                db_log("warning", "orchestrator.risk", reason)
                return (False, Decimal("0"), reason)

            # 5. If proposed value fits: allow as-is
            if proposed_value <= available_capital:
                return (True, proposed_quantity, "OK")

            # 6. If proposed value is too large: size down to available
            adjusted_quantity = available_capital / entry_price

            # Round to 8 decimal places for crypto
            adjusted_quantity = adjusted_quantity.quantize(CRYPTO_QUANTITY_PRECISION)

            reason = (
                f"Position sized down to fit capital limit. "
                f"Using ${available_capital:.2f} available"
            )

            db_log(
                "warning",
                "orchestrator.risk",
                f"Position sized down: proposed ${proposed_value:.2f} -> "
                f"adjusted ${available_capital:.2f} (capital limit)",
            )

            return (True, adjusted_quantity, reason)

        except Exception as e:
            db_log("error", "orchestrator.risk", f"Error checking capital limit: {e}")
            return False, Decimal("0"), f"error checking capital limit: {e}"

    async def check_concurrent_positions(self) -> tuple[bool, str]:
        """Check if a new trade can open based on available capital.

        Capital-based check (replaces the old fixed count=5 limit):
        - Deployed capital = SUM(entry_price * quantity) for all open trades.
        - Available = MAX_OPEN_POSITIONS_CAPITAL - deployed.
        - Reject if available < MIN_CAPITAL_TO_DEPLOY (can't fit even the
          smallest trade) OR open_count >= MAX_CONCURRENT_POSITIONS (sanity cap).

        The actual per-trade sizing and final fit is enforced later by
        check_capital_limit() and the Risk Management agent's dynamic sizer.

        Returns:
            Tuple of (ok, rejection_reason)
        """
        try:
            client = get_supabase_client()

            # Fetch active portfolio to scope queries (defect S2)
            portfolio = get_active_portfolio(client, "id")
            portfolio_id = portfolio.get("id") if portfolio else None

            # Fetch entry_price + quantity to compute deployed capital
            q = (
                client.table("trades")
                .select("entry_price, quantity, remaining_quantity")
                .eq("status", "open")
            )
            if portfolio_id:
                q = q.eq("portfolio_id", str(portfolio_id))
            result = q.execute()

            rows = result.data or []
            open_count = len(rows)

            deployed_capital = Decimal("0")
            for trade in rows:
                entry_price = safe_decimal(trade.get("entry_price"))
                remaining = trade.get("remaining_quantity")
                quantity = safe_decimal(
                    remaining if remaining is not None else trade.get("quantity")
                )
                deployed_capital += entry_price * quantity

            max_capital = Decimal(str(MAX_OPEN_POSITIONS_CAPITAL))
            min_deploy = Decimal(str(MIN_CAPITAL_TO_DEPLOY))
            available_capital = max_capital - deployed_capital

            # Sanity cap (high) — prevents runaway trade creation in edge cases
            if open_count >= MAX_CONCURRENT_POSITIONS:
                reason = (
                    f"concurrent positions sanity cap reached "
                    f"({open_count}/{MAX_CONCURRENT_POSITIONS})"
                )
                db_log(
                    "warning",
                    "orchestrator.risk",
                    f"Concurrent sanity cap: {open_count}/{MAX_CONCURRENT_POSITIONS}",
                )
                return False, reason

            # Capital-based limit — the real gate
            if available_capital < min_deploy:
                reason = (
                    f"capital limit reached: ${deployed_capital:.2f} of "
                    f"${max_capital} deployed, available ${available_capital:.2f} "
                    f"< min ${min_deploy}"
                )
                db_log(
                    "warning",
                    "orchestrator.risk",
                    f"Capital-based concurrent check failed: {reason}",
                )
                return False, reason

            db_log(
                "debug",
                "orchestrator.risk",
                f"Concurrent positions OK: {open_count} open, "
                f"deployed ${deployed_capital:.2f}/${max_capital}, "
                f"available ${available_capital:.2f}",
            )
            return True, ""

        except Exception as e:
            db_log(
                "error",
                "orchestrator.risk",
                f"Error checking concurrent positions: {e}",
            )
            return False, f"error checking concurrent positions: {e}"

    def calculate_stop_loss(
        self, entry_price: Decimal, direction: str, atr: Decimal
    ) -> Decimal:
        """Calculate ATR-based stop-loss price.

        BUY: entry_price - (ATR * ATR_STOP_LOSS_MULTIPLIER)
        SELL: entry_price + (ATR * ATR_STOP_LOSS_MULTIPLIER)

        Args:
            entry_price: Entry price
            direction: 'buy' or 'sell'
            atr: Average True Range value

        Returns:
            Calculated stop-loss price
        """
        multiplier = Decimal(str(ATR_STOP_LOSS_MULTIPLIER))
        atr_value = Decimal(str(atr))

        if direction.lower() == "buy":
            stop_loss = entry_price - (atr_value * multiplier)
        else:
            stop_loss = entry_price + (atr_value * multiplier)

        db_log(
            "debug",
            "orchestrator.risk",
            f"Calculated stop-loss: {direction} entry=${entry_price} "
            f"atr=${atr_value} SL=${stop_loss}",
        )

        return stop_loss

    def calculate_take_profit(
        self, entry_price: Decimal, direction: str, atr: Decimal
    ) -> Decimal:
        """Calculate ATR-based take-profit price.

        BUY: entry_price + (ATR * ATR_TAKE_PROFIT_MULTIPLIER)
        SELL: entry_price - (ATR * ATR_TAKE_PROFIT_MULTIPLIER)

        2:1 reward/risk ratio (3.0 / 1.5 = 2.0).

        Args:
            entry_price: Entry price
            direction: 'buy' or 'sell'
            atr: Average True Range value

        Returns:
            Calculated take-profit price
        """
        multiplier = Decimal(str(ATR_TAKE_PROFIT_MULTIPLIER))
        atr_value = Decimal(str(atr))

        if direction.lower() == "buy":
            take_profit = entry_price + (atr_value * multiplier)
        else:
            take_profit = entry_price - (atr_value * multiplier)

        db_log(
            "debug",
            "orchestrator.risk",
            f"Calculated take-profit: {direction} entry=${entry_price} "
            f"atr=${atr_value} TP=${take_profit}",
        )

        return take_profit

    async def check_circuit_breaker(self) -> tuple[bool, str]:
        """Check and auto-trigger circuit breaker if threshold exceeded.

        Circuit breaker triggers when:
        daily_pnl / initial_capital ≤ -DAILY_LOSS_CIRCUIT_BREAKER_PCT

        If threshold is exceeded but is_trading_halted=false, this method
        WILL auto-trigger the circuit breaker (update DB + Telegram alert).

        Returns:
            Tuple of (is_halted, reason)
        """
        try:
            client = get_supabase_client()

            portfolio = get_active_portfolio(
                client,
                "is_trading_halted, daily_pnl, initial_capital, halt_reason",
            )

            if not portfolio:
                return True, "portfolio not found"
            is_trading_halted = portfolio.get("is_trading_halted", False)
            daily_pnl = Decimal(str(portfolio.get("daily_pnl", 0)))
            initial_capital = Decimal(
                str(portfolio.get("initial_capital", INITIAL_CAPITAL))
            )

            # Already halted?
            if is_trading_halted:
                reason = portfolio.get("halt_reason", "Circuit breaker active")
                db_log(
                    "warning",
                    "orchestrator.risk",
                    f"Circuit breaker already active: {reason}",
                )
                return True, reason

            # Check if should trigger
            if initial_capital > 0:
                loss_ratio = daily_pnl / initial_capital
                if loss_ratio <= Decimal(str(-DAILY_LOSS_CIRCUIT_BREAKER_PCT)):
                    reason = (
                        f"daily loss ({float(loss_ratio) * 100:.1f}%) "
                        f"exceeds threshold ({DAILY_LOSS_CIRCUIT_BREAKER_PCT * 100}%)"
                    )
                    db_log(
                        "warning",
                        "orchestrator.risk",
                        f"Circuit breaker threshold exceeded: {reason}",
                    )
                    # AUTO-TRIGGER: threshold exceeded but not yet halted — trigger now
                    await self.trigger_circuit_breaker(daily_pnl)
                    return True, reason

            db_log("debug", "orchestrator.risk", "Circuit breaker check passed")
            return False, ""

        except Exception as e:
            db_log("error", "orchestrator.risk", f"Error checking circuit breaker: {e}")
            return True, f"error checking circuit breaker: {e}"

    async def check_trading_paused(self) -> tuple[bool, str]:
        """Check if trading is manually paused by the operator.

        Unlike the circuit breaker, this is a manual operator action and is
        NOT auto-cleared at midnight UTC. The operator must explicitly resume.

        Returns:
            Tuple of (is_paused, reason)
        """
        try:
            client = get_supabase_client()
            portfolio = get_active_portfolio(client, "is_trading_paused, pause_reason")

            if not portfolio:
                return False, ""
            is_paused = portfolio.get("is_trading_paused", False)

            if is_paused:
                reason = portfolio.get("pause_reason") or "Trading paused by operator"
                db_log(
                    "warning",
                    "orchestrator.risk",
                    f"Trading is paused: {reason}",
                )
                return True, reason

            return False, ""

        except Exception as e:
            db_log("error", "orchestrator.risk", f"Error checking trading pause: {e}")
            return True, f"error checking trading pause: {e}"

    async def trigger_circuit_breaker(self, daily_pnl: Decimal) -> None:
        """Trigger the circuit breaker.

        Sets portfolio.is_trading_halted=true, creates SystemAlert,
        and sends Telegram notification. Uses optimistic locking (FR-034)
        to prevent concurrent modification conflicts.

        Args:
            daily_pnl: Current daily P&L (negative)
        """
        try:
            # Fetch portfolio id and initial_capital for optimistic update (defect S2)
            client = get_supabase_client()
            portfolio = get_active_portfolio(client, "id, initial_capital")
            if not portfolio:
                db_log(
                    "error",
                    "orchestrator.risk",
                    "No active portfolio found for circuit breaker",
                )
                return

            portfolio_id = portfolio["id"]
            initial_capital = safe_decimal(
                portfolio.get("initial_capital") or INITIAL_CAPITAL
            )

            # Update portfolio with optimistic locking (FR-034)
            halt_reason = (
                f"Daily loss circuit breaker triggered: "
                f"{float(daily_pnl) / float(initial_capital) * 100:.1f}% of initial capital"
            )

            try:
                await optimistic_update_with_retry(
                    table="portfolio",
                    record_id=portfolio_id,
                    updates={
                        "is_trading_halted": True,
                        "halt_reason": halt_reason,
                    },
                )
            except OptimisticLockError as e:
                db_log(
                    "warning",
                    "orchestrator.risk",
                    f"Circuit breaker update conflict (will retry next cycle): {e}",
                )
                # Non-fatal: circuit breaker will be re-evaluated on next check
                return

            # Create system alert
            system_alert(
                severity="critical",
                category="circuit_breaker",
                title="Circuit Breaker Triggered",
                message=halt_reason,
                agent_name="orchestrator",
            )

            # Send Telegram notification
            if self._telegram:
                await self._telegram.send_circuit_breaker_triggered(daily_pnl)

            log(
                "WARNING",
                "orchestrator",
                f"Circuit breaker triggered: daily_pnl=${daily_pnl}",
                daily_pnl=str(daily_pnl),
                halt_reason=halt_reason,
            )

            db_log(
                "warning",
                "orchestrator.risk",
                f"Circuit breaker triggered: {halt_reason}",
            )

        except Exception as e:
            db_log(
                "error", "orchestrator.risk", f"Failed to trigger circuit breaker: {e}"
            )
            log(
                "ERROR",
                "orchestrator",
                f"Circuit breaker trigger failed: {e}",
                error=str(e),
            )

    async def run_all_checks(
        self,
        entry_price: Decimal,
        direction: str,
        atr: Decimal,
        asset_type: str,
    ) -> RiskCheckResult:
        """Run all risk checks in order.

        Checks:
        1. Circuit breaker
        2. Concurrent positions
        3. Position size

        Stops at first failure. Calculates stop-loss/take-profit on success.

        Args:
            entry_price: Current asset price
            direction: 'buy' or 'sell'
            atr: Average True Range value
            asset_type: 'crypto' or 'stock'

        Returns:
            RiskCheckResult with all check results and calculated prices
        """
        result = RiskCheckResult()

        # Check 0: Manual trading pause (operator kill-switch)
        paused, pause_reason = await self.check_trading_paused()
        if paused:
            result.daily_loss_ok = False
            result.rejection_reason = pause_reason
            log(
                "WARNING",
                "orchestrator",
                "Risk check failed: trading paused by operator",
                reason=pause_reason,
            )
            return result

        # Check 1: Circuit breaker
        cb_halted, cb_reason = await self.check_circuit_breaker()
        if cb_halted:
            result.daily_loss_ok = False
            result.rejection_reason = cb_reason
            log(
                "WARNING",
                "orchestrator",
                "Risk check failed: circuit breaker",
                reason=cb_reason,
            )
            return result

        result.daily_loss_ok = True

        # Check 2: Concurrent positions
        cp_ok, cp_reason = await self.check_concurrent_positions()
        if not cp_ok:
            result.concurrent_positions_ok = False
            result.rejection_reason = cp_reason
            log(
                "WARNING",
                "orchestrator",
                "Risk check failed: concurrent positions",
                reason=cp_reason,
            )
            return result

        result.concurrent_positions_ok = True

        # Check 3: Position size
        ps_ok, ps_reason, position_size_usd = await self.check_position_size(
            entry_price, asset_type
        )
        if not ps_ok:
            result.position_size_ok = False
            result.rejection_reason = ps_reason
            log(
                "WARNING",
                "orchestrator",
                "Risk check failed: position size",
                reason=ps_reason,
            )
            return result

        result.position_size_ok = True
        result.position_size_usd = position_size_usd

        # All checks passed — calculate SL/TP
        stop_loss = self.calculate_stop_loss(entry_price, direction, atr)
        take_profit = self.calculate_take_profit(entry_price, direction, atr)

        result.stop_loss_price = stop_loss
        result.take_profit_price = take_profit

        log(
            "INFO",
            "orchestrator",
            f"Risk checks passed: SL=${stop_loss}, TP=${take_profit}",
            entry_price=str(entry_price),
            direction=direction,
            stop_loss=str(stop_loss),
            take_profit=str(take_profit),
        )

        return result

    async def run_manual_checks(
        self,
        entry_price: Decimal,
        direction: str,
        asset_type: str,
        proposed_quantity: Decimal | None = None,
    ) -> RiskCheckResult:
        """Run risk checks for manual trades (FR-033).

        Runs ONLY the risk management checks (circuit breaker, concurrent
        positions, position size). Does NOT check Shariah compliance or
        signal agreement — those are bypassed with operator_override.

        Calculates stop-loss/take-profit using a default ATR multiplier
        since manual trades may not have technical analysis data.

        Args:
            entry_price: Current asset price
            direction: 'buy' or 'sell'
            asset_type: 'crypto', 'us_stock', or 'gulf_stock'
            proposed_quantity: Explicit quantity supplied by the operator;
                validated against the 2% position-size cap.

        Returns:
            RiskCheckResult with check results and calculated prices
        """
        result = RiskCheckResult()

        # Check 0: Manual trading pause (ALWAYS enforced)
        paused, pause_reason = await self.check_trading_paused()
        if paused:
            result.daily_loss_ok = False
            result.rejection_reason = pause_reason
            log(
                "WARNING",
                "orchestrator",
                "Manual trade risk check failed: trading paused by operator",
                reason=pause_reason,
            )
            return result

        # Check 1: Circuit breaker (ALWAYS enforced)
        cb_halted, cb_reason = await self.check_circuit_breaker()
        if cb_halted:
            result.daily_loss_ok = False
            result.rejection_reason = cb_reason
            log(
                "WARNING",
                "orchestrator",
                "Manual trade risk check failed: circuit breaker",
                reason=cb_reason,
            )
            return result

        result.daily_loss_ok = True

        # Check 2: Concurrent positions (ALWAYS enforced)
        cp_ok, cp_reason = await self.check_concurrent_positions()
        if not cp_ok:
            result.concurrent_positions_ok = False
            result.rejection_reason = cp_reason
            log(
                "WARNING",
                "orchestrator",
                "Manual trade risk check failed: concurrent positions",
                reason=cp_reason,
            )
            return result

        result.concurrent_positions_ok = True

        # Check 3: Position size (ALWAYS enforced)
        ps_ok, ps_reason, position_size_usd = await self.check_position_size(
            entry_price, asset_type, proposed_quantity=proposed_quantity
        )
        if not ps_ok:
            result.position_size_ok = False
            result.rejection_reason = ps_reason
            log(
                "WARNING",
                "orchestrator",
                "Manual trade risk check failed: position size",
                reason=ps_reason,
            )
            return result

        result.position_size_ok = True
        result.position_size_usd = position_size_usd

        # For manual trades, calculate SL/TP using a default ATR estimate
        # (2% of entry price as fallback ATR for SL/TP calculation)
        default_atr = entry_price * DEFAULT_ATR_FALLBACK_PCT
        stop_loss = self.calculate_stop_loss(entry_price, direction, default_atr)
        take_profit = self.calculate_take_profit(entry_price, direction, default_atr)

        result.stop_loss_price = stop_loss
        result.take_profit_price = take_profit

        log(
            "INFO",
            "orchestrator",
            f"Manual trade risk checks passed: SL=${stop_loss}, TP=${take_profit}",
            entry_price=str(entry_price),
            direction=direction,
            stop_loss=str(stop_loss),
            take_profit=str(take_profit),
        )

        return result
