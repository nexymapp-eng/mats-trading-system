"""
Weekly Strategy Analyzer — Task H

يعمل كل أحد 8:00 AM UTC (يُضاف لـ APScheduler في الـ orchestrator).
يحلل الصفقات المغلقة خلال الأسبوع ويكتشف أنماط الأداء.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from shared.logger import log
from shared.supabase_client import get_supabase_client

try:
    from agents.orchestrator.telegram_bot import TelegramNotifier

    _TELEGRAM_AVAILABLE = True
except ImportError:
    _TELEGRAM_AVAILABLE = False


def _win_rate(trades: list[dict]) -> float:
    if not trades:
        return 0.0
    wins = sum(1 for t in trades if float(t.get("pnl") or 0) > 0)
    return wins / len(trades) * 100


def _avg_pnl(trades: list[dict]) -> float:
    if not trades:
        return 0.0
    return sum(float(t.get("pnl") or 0) for t in trades) / len(trades)


def _total_pnl(trades: list[dict]) -> float:
    return sum(float(t.get("pnl") or 0) for t in trades)


def _segment_by_regime(trades: list[dict]) -> dict[str, list[dict]]:
    result: dict[str, list[dict]] = {}
    for t in trades:
        regime = t.get("market_regime_at_entry") or "UNKNOWN"
        result.setdefault(regime, []).append(t)
    return result


def _segment_by_score(trades: list[dict]) -> dict[str, list[dict]]:
    """Segment by decision_score ranges."""
    buckets = {
        "65-70": [],
        "70-75": [],
        "75-80": [],
        "80-90": [],
        "90+": [],
    }
    for t in trades:
        score = float(t.get("decision_score") or 0)
        if score >= 90:
            buckets["90+"].append(t)
        elif 80 <= score < 90:
            buckets["80-90"].append(t)
        elif 75 <= score < 80:
            buckets["75-80"].append(t)
        elif 70 <= score < 75:
            buckets["70-75"].append(t)
        elif 65 <= score < 70:
            buckets["65-70"].append(t)
    return buckets


def _segment_by_mtf(trades: list[dict]) -> dict[str, list[dict]]:
    """Segment by MTF bullish timeframe count (from mtf_alignment_score proxy)."""
    buckets: dict[str, list[dict]] = {"1/3": [], "2/3": [], "3/3": []}
    for t in trades:
        score = float(t.get("mtf_alignment_score") or 0)
        if score >= 90:
            buckets["3/3"].append(t)
        elif score >= 50:
            buckets["2/3"].append(t)
        else:
            buckets["1/3"].append(t)
    return buckets


def _segment_by_hour(trades: list[dict]) -> dict[str, list[dict]]:
    """Segment by UTC hour of entry."""
    buckets: dict[str, list[dict]] = {
        "0-6": [],
        "6-12": [],
        "12-18": [],
        "18-24": [],
    }
    for t in trades:
        opened = t.get("opened_at") or ""
        try:
            dt = datetime.fromisoformat(opened.replace("Z", "+00:00"))
            hour = dt.hour
            if hour < 6:
                buckets["0-6"].append(t)
            elif hour < 12:
                buckets["6-12"].append(t)
            elif hour < 18:
                buckets["12-18"].append(t)
            else:
                buckets["18-24"].append(t)
        except Exception as exc:
            log(
                "warning",
                "weekly_analyzer",
                f"Failed to parse opened_at '{opened}': {exc}",
            )
    return buckets


async def analyze_weekly_performance() -> None:
    """
    الدالة الرئيسية — تُستدعى كل أحد 8:00 UTC.
    تحلل الصفقات المغلقة خلال 7 أيام وتُرسل التقرير عبر Telegram.
    """
    log("info", "weekly_analyzer", "Starting weekly strategy analysis")

    try:
        client = get_supabase_client()
        now = datetime.now(UTC)
        week_start = now - timedelta(days=7)
        week_start_str = week_start.isoformat()

        # جلب الصفقات المغلقة
        result = (
            client.table("trades")
            .select(
                "id, symbol, pnl, pnl_pct, decision_score, market_regime_at_entry, "
                "mtf_alignment_score, opened_at, closed_at, close_reason"
            )
            .eq("status", "closed")
            .gte("closed_at", week_start_str)
            .execute()
        )
        trades = result.data or []

        if not trades:
            log(
                "info",
                "weekly_analyzer",
                "No closed trades this week — skipping report",
            )
            return

        total = len(trades)
        wins = sum(1 for t in trades if float(t.get("pnl") or 0) > 0)
        wr = wins / total * 100 if total else 0
        t_pnl = _total_pnl(trades)

        # Segment analysis
        segments_to_analyze = [
            ("market_regime", _segment_by_regime(trades)),
            ("score_range", _segment_by_score(trades)),
            ("mtf_alignment", _segment_by_mtf(trades)),
            ("hour_utc", _segment_by_hour(trades)),
        ]

        weak_segments: list[tuple[str, dict]] = []
        strong_segments: list[tuple[str, dict]] = []
        recommendations: list[dict] = []

        for seg_type, seg_buckets in segments_to_analyze:
            for seg_val, seg_trades in seg_buckets.items():
                if len(seg_trades) < 2:  # too few samples
                    continue
                seg_wr = _win_rate(seg_trades)
                seg_avg = _avg_pnl(seg_trades)
                seg_total = _total_pnl(seg_trades)

                label = f"{seg_type}:{seg_val}"
                data = {
                    "win_rate": seg_wr,
                    "count": len(seg_trades),
                    "avg_pnl": seg_avg,
                    "total_pnl": seg_total,
                }

                if seg_wr < 40:
                    weak_segments.append((label, data))
                elif seg_wr >= 65:
                    strong_segments.append((label, data))

                # Build recommendation if performance is weak
                rec_text: str | None = None
                if seg_wr < 35 and len(seg_trades) >= 3:
                    if seg_type == "market_regime":
                        rec_text = f"رفع threshold لـ {seg_val}"
                    elif seg_type == "score_range":
                        rec_text = f"رفع الحد الأدنى فوق {seg_val}"
                    else:
                        rec_text = f"مراجعة قواعد {label}"

                if rec_text:
                    recommendations.append(
                        {
                            "symbol": label,
                            "asset_type": seg_type,
                            "recommendation": rec_text,
                            "confidence": round(seg_wr, 2),
                            "reason": f"Sample size: {len(seg_trades)}, Avg PnL: ${seg_avg:.2f}, Total PnL: ${seg_total:.2f}",
                        }
                    )

        # حفظ في strategy_recommendations
        if recommendations:
            try:
                client.table("strategy_recommendations").insert(
                    recommendations
                ).execute()
                log(
                    "info",
                    "weekly_analyzer",
                    f"Saved {len(recommendations)} recommendations",
                )
            except Exception as e:
                log("error", "weekly_analyzer", f"Failed to save recommendations: {e}")

        # بناء رسالة Telegram
        report_lines = [
            "📊 *تقرير الاستراتيجية الأسبوعي*",
            f"الفترة: {week_start.strftime('%Y-%m-%d')} → {now.strftime('%Y-%m-%d')}",
            f"الصفقات: {total} | الرابح: {wins} | Win Rate: {wr:.1f}%",
            f"إجمالي PnL: ${t_pnl:+.2f}",
        ]

        if weak_segments:
            report_lines.append("\n🔴 *نقاط الضعف:*")
            for label, data in sorted(weak_segments, key=lambda x: x[1]["win_rate"])[
                :5
            ]:
                report_lines.append(
                    f"  • {label}: WR {data['win_rate']:.0f}% ({data['count']} صفقة, PnL ${data['total_pnl']:+.2f})"
                )

        if strong_segments:
            report_lines.append("\n🟢 *نقاط القوة:*")
            for label, data in sorted(strong_segments, key=lambda x: -x[1]["win_rate"])[
                :5
            ]:
                report_lines.append(
                    f"  • {label}: WR {data['win_rate']:.0f}% ({data['count']} صفقة, PnL ${data['total_pnl']:+.2f})"
                )

        report_msg = "\n".join(report_lines)

        if _TELEGRAM_AVAILABLE:
            try:
                notifier = TelegramNotifier()
                await notifier.send_message(report_msg)
                log("info", "weekly_analyzer", "Weekly report sent via Telegram")
            except Exception as e:
                log("warning", "weekly_analyzer", f"Telegram send failed: {e}")

        log(
            "info",
            "weekly_analyzer",
            f"Weekly analysis complete: {total} trades, WR={wr:.1f}%",
        )

    except Exception as exc:
        log("error", "weekly_analyzer", f"Weekly analysis failed: {exc}")


def register_weekly_job(scheduler) -> None:
    """Register weekly analyzer job with APScheduler."""
    from apscheduler.triggers.cron import CronTrigger

    scheduler.add_job(
        analyze_weekly_performance,
        CronTrigger(day_of_week="sun", hour=8, minute=0, timezone="UTC"),
        id="weekly_strategy_analyzer",
        name="Weekly Strategy Analyzer",
        replace_existing=True,
        misfire_grace_time=3600,  # 1 hour grace
    )
    log(
        "info",
        "weekly_analyzer",
        "Weekly strategy analyzer job registered (Sun 08:00 UTC)",
    )
