"""
Entry Confirmation — Task G

يُقرر هل الصفقة تحتاج تأكيد شمعة أم يمكن الدخول فوراً.
النمط يُحفظ في pending_entries وينتظر تأكيداً في دورة المسح التالية.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from shared.logger import log
from shared.risk_constants import (
    PATTERNS_REQUIRING_CONFIRMATION,
    PENDING_ENTRY_EXPIRY_MINUTES,
)
from shared.supabase_client import get_supabase_client


async def needs_confirmation(
    tech_report: dict[str, Any],
    direction: str,
    combined_score: float,
    effective_threshold: float,
) -> dict[str, Any]:
    """
    يحدد هل الصفقة تحتاج تأكيد شمعة قبل الدخول.

    Returns:
        {
            "needs_wait": bool,
            "reason": str,
            "confirmation_type": "candle_close" | "immediate",
            "expires_minutes": int,
        }

    يحتاج تأكيد إذا:
      - تم اكتشاف نمط شمعة من PATTERNS_REQUIRING_CONFIRMATION
      - أو السعر اخترق مستوى S/R للتو (distance < 0.3%)

    لا يحتاج تأكيد إذا:
      - الإشارة من RSI/MACD/EMA فقط (لا أنماط شمعة)
      - أو الـ MTF alignment كامل (3/3 TFs)
      - أو combined_score >= effective_threshold + 10 (إشارة قوية جداً)
    """
    patterns = tech_report.get("patterns_detected") or []
    bullish_tf_count = int(tech_report.get("bullish_tf_count") or 0)
    current_price = float(tech_report.get("current_price") or 0)
    support_levels = tech_report.get("support_levels") or []
    resistance_levels = tech_report.get("resistance_levels") or []

    # Check for existing confirmed pending entry (latest valid confirmed row)
    symbol = tech_report.get("symbol", "")
    try:
        client = get_supabase_client()
        res = (
            client.table("pending_entries")
            .select("*")
            .eq("symbol", symbol)
            .eq("confirmed", True)
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        if res.data:
            pending_entry = res.data[0]
            expires_at_raw = pending_entry.get("expires_at")
            is_expired = False
            if expires_at_raw:
                try:
                    exp_dt = datetime.fromisoformat(
                        str(expires_at_raw).replace("Z", "+00:00")
                    )
                    if datetime.now(UTC) > exp_dt:
                        is_expired = True
                except Exception:
                    pass
            if not is_expired:
                # Clean up confirmed entry and proceed
                client.table("pending_entries").delete().eq(
                    "id", pending_entry["id"]
                ).execute()
                return {
                    "needs_wait": False,
                    "reason": "Previous pending entry was confirmed",
                    "confirmation_type": "immediate",
                    "expires_minutes": 0,
                }
            else:
                client.table("pending_entries").delete().eq(
                    "id", pending_entry["id"]
                ).execute()
    except Exception as e:
        log(
            "warning",
            "entry_confirmation",
            f"Error checking pending entries for {symbol}: {e}",
        )

    # Strong signal — skip confirmation
    if bullish_tf_count == 3:
        return {
            "needs_wait": False,
            "reason": "Full MTF alignment (3/3) — immediate entry",
            "confirmation_type": "immediate",
            "expires_minutes": 0,
        }

    # Very high score — skip confirmation
    try:
        score_val = float(combined_score)
        thresh_val = float(effective_threshold)
    except (TypeError, ValueError):
        score_val = 0.0
        thresh_val = 60.0

    if score_val >= thresh_val + 10:
        return {
            "needs_wait": False,
            "reason": f"Score {score_val:.1f} far above threshold {thresh_val} (+10) — immediate",
            "confirmation_type": "immediate",
            "expires_minutes": 0,
        }

    # Check for patterns requiring confirmation
    matched_pattern: str | None = None
    for pattern in patterns:
        pattern_name = (
            pattern if isinstance(pattern, str) else pattern.get("name", "")
        ).lower()
        for req_pattern in PATTERNS_REQUIRING_CONFIRMATION:
            if req_pattern in pattern_name:
                matched_pattern = pattern_name
                break
        if matched_pattern:
            break

    if matched_pattern:
        return {
            "needs_wait": True,
            "reason": f"Pattern '{matched_pattern}' detected — waiting for confirmation candle",
            "confirmation_type": "candle_close",
            "expires_minutes": PENDING_ENTRY_EXPIRY_MINUTES,
        }

    # Check S/R proximity (fresh breakout needs confirmation)
    if current_price > 0:
        for level in resistance_levels if direction == "BUY" else support_levels:
            try:
                level_f = float(level)
                distance_pct = abs(current_price - level_f) / current_price * 100
                if distance_pct < 0.3:
                    return {
                        "needs_wait": True,
                        "reason": f"Price {distance_pct:.2f}% from S/R {level_f:.2f} — waiting for breakout confirmation",
                        "confirmation_type": "candle_close",
                        "expires_minutes": PENDING_ENTRY_EXPIRY_MINUTES,
                    }
            except (TypeError, ValueError):
                continue

    # Default: immediate entry
    return {
        "needs_wait": False,
        "reason": "No confirmation pattern detected — immediate entry",
        "confirmation_type": "immediate",
        "expires_minutes": 0,
    }


async def save_pending_entry(
    symbol: str,
    asset_type: str,
    direction: str,
    tech_report_id: str | None,
    sentiment_report_id: str | None,
    combined_score: float,
    effective_threshold: float,
    decision_rationale: str,
    trigger_reason: str,
) -> str | None:
    """
    يحفظ صفقة معلّقة في pending_entries مع تنظيف أي إدخال سابق غير مؤكد لمنع التكرار.
    Returns the pending entry UUID or None on failure.
    """
    try:
        client = get_supabase_client()
        expires_at = datetime.now(UTC) + timedelta(minutes=PENDING_ENTRY_EXPIRY_MINUTES)

        try:
            combined_score_clean = max(0.0, min(100.0, float(combined_score)))
        except (TypeError, ValueError):
            combined_score_clean = 0.0

        try:
            effective_threshold_clean = max(0.0, min(100.0, float(effective_threshold)))
        except (TypeError, ValueError):
            effective_threshold_clean = 60.0

        # Clean up existing unconfirmed entries for this symbol to prevent duplicate accumulation
        try:
            client.table("pending_entries").delete().eq("symbol", symbol).eq(
                "confirmed", False
            ).execute()
        except Exception as del_exc:
            log(
                "warning",
                "entry_confirmation",
                f"Failed to clean old pending entries for {symbol}: {del_exc}",
            )

        record = {
            "symbol": symbol,
            "asset_type": asset_type,
            "direction": direction,
            "confirmation_type": "candle_close",
            "tech_report_id": tech_report_id,
            "sentiment_report_id": sentiment_report_id,
            "combined_score": combined_score_clean,
            "effective_threshold": effective_threshold_clean,
            "decision_rationale": decision_rationale,
            "trigger_reason": trigger_reason,
            "expires_at": expires_at.isoformat(),
            "confirmed": False,
        }
        result = client.table("pending_entries").insert(record).execute()
        if result.data:
            pending_id = result.data[0]["id"]
            log(
                "info",
                "entry_confirmation",
                f"Saved pending entry {pending_id} for {symbol}",
            )
            return pending_id
        return None
    except Exception as exc:
        log(
            "error",
            "entry_confirmation",
            f"Failed to save pending entry for {symbol}: {exc}",
        )
        return None


def _entry_price_for(client: Any, entry: dict[str, Any]) -> Decimal | None:
    """Signal-time entry price for a pending entry.

    Uses the stored ``entry_price`` column when present, otherwise falls back
    to the ``current_price`` of the technical report the signal was based on.

    Returns:
        Positive Decimal entry price, or None when unavailable.
    """
    raw = entry.get("entry_price")
    if raw is not None:
        try:
            value = Decimal(str(raw))
            if value > 0:
                return value
        except (TypeError, ValueError):
            pass

    report_id = entry.get("tech_report_id")
    if report_id:
        try:
            res = (
                client.table("technical_reports")
                .select("current_price")
                .eq("id", report_id)
                .limit(1)
                .execute()
            )
            if res.data and res.data[0].get("current_price"):
                value = Decimal(str(res.data[0]["current_price"]))
                if value > 0:
                    return value
        except Exception as exc:
            log(
                "warning",
                "entry_confirmation",
                f"Failed to read entry price from report {report_id}: {exc}",
            )
    return None


async def _candle_confirmed(client: Any, entry: dict[str, Any]) -> bool:
    """Check that a new candle has closed in the pending entry's direction.

    - BUY  → current price must be strictly above the signal-time entry price.
    - SELL → current price must be strictly below the signal-time entry price.

    Fail-safe: whenever the price cannot be verified (fetch failure, missing
    entry price, stale data) we return False so the entry keeps waiting instead
    of being auto-confirmed. It will expire via its own expiry window.
    """
    direction = str(entry.get("direction") or "buy").lower()
    if direction not in ("buy", "sell"):
        log(
            "warning",
            "entry_confirmation",
            f"Unknown direction {direction!r} — cannot confirm {entry.get('symbol')}",
        )
        return False

    entry_price = _entry_price_for(client, entry)
    if entry_price is None:
        log(
            "warning",
            "entry_confirmation",
            f"No entry price for {entry.get('symbol')} — waiting for confirmation",
        )
        return False

    symbol = str(entry.get("symbol") or "")
    try:
        from shared.asset_types import resolve_asset_type
        from shared.price_fetcher import get_current_price

        resolved = resolve_asset_type(symbol, entry.get("asset_type"))
        price_result = await asyncio.to_thread(get_current_price, symbol, resolved)
        # S3/F13-1 (Fail-Safe): a stale price (previous_close / historical /
        # delayed fallback) cannot confirm a candle direction — keep waiting.
        if getattr(price_result, "is_stale", False):
            log(
                "warning",
                "entry_confirmation",
                f"Stale price for {symbol} (source={price_result.source}) — waiting for confirmation",
            )
            return False
        current_price = Decimal(str(price_result.price))
    except Exception as exc:
        log(
            "warning",
            "entry_confirmation",
            f"Price fetch failed for {symbol} — waiting: {exc}",
        )
        return False

    if current_price <= 0:
        log(
            "warning",
            "entry_confirmation",
            f"Invalid current price {current_price} for {symbol} — waiting",
        )
        return False

    if direction == "buy":
        return current_price > entry_price
    return current_price < entry_price


async def check_and_confirm_pending_entries() -> None:
    """
    يُفحص من scanner كل دورة:
    - يجلب pending_entries غير منتهية الصلاحية
    - إذا أغلقت شمعة جديدة في نفس اتجاه الإشارة (تحقق سعري فعلي) → confirmed = True
    - إذا انتهت الصلاحية → يُسجّل تنبيه ويحذف
    """
    try:
        client = get_supabase_client()
        now = datetime.now(UTC)

        result = (
            client.table("pending_entries").select("*").eq("confirmed", False).execute()
        )
        pending = result.data or []

        if not pending:
            return

        log("info", "entry_confirmation", f"Checking {len(pending)} pending entries")

        for entry in pending:
            symbol = entry["symbol"]
            expires_at_str = entry["expires_at"]

            try:
                expires_at = datetime.fromisoformat(
                    expires_at_str.replace("Z", "+00:00")
                )
                if now > expires_at:
                    client.table("pending_entries").delete().eq(
                        "id", entry["id"]
                    ).execute()
                    client.table("system_alerts").insert(
                        {
                            "severity": "info",
                            "category": "trade_filter",
                            "title": f"Pending entry expired: {symbol}",
                            "message": f"Pending entry for {symbol} expired without confirmation",
                            "created_at": now.isoformat(),
                        }
                    ).execute()
                    log(
                        "info",
                        "entry_confirmation",
                        f"Pending entry expired for {symbol}",
                    )
                    continue

                # Real confirmation: the new candle must have closed in the
                # signal direction. If it has not (or cannot be verified), the
                # entry keeps waiting until it expires — never auto-confirm.
                if not await _candle_confirmed(client, entry):
                    log(
                        "info",
                        "entry_confirmation",
                        f"Pending entry for {symbol} not yet confirmed by candle — waiting",
                    )
                    continue

                client.table("pending_entries").update({"confirmed": True}).eq(
                    "id", entry["id"]
                ).execute()
                log(
                    "info",
                    "entry_confirmation",
                    f"Pending entry confirmed for {symbol} (candle closed in signal direction)",
                )

            except Exception as exc:
                log(
                    "warning",
                    "entry_confirmation",
                    f"Error while confirming pending entry for {symbol}: {exc}",
                )

    except Exception as exc:
        log("error", "entry_confirmation", f"Failed to check pending entries: {exc}")
