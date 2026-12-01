"""One-off diagnostic: why has the system not opened any trade for weeks?

Reads real DB state to pinpoint the blocking gate. Read-only.
"""

from __future__ import annotations

import sys
from collections import Counter
from datetime import UTC, datetime, timedelta

sys.path.insert(0, ".")

from shared.supabase_client import get_supabase_client


def main() -> None:
    client = get_supabase_client()
    print("=" * 70)
    print("MATS NO-TRADES DIAGNOSTIC")
    print("=" * 70)

    # 1) Portfolio / circuit breaker
    port = client.table("portfolio").select("*").limit(1).execute()
    if port.data:
        p = port.data[0]
        print("\n[PORTFOLIO]")
        print(f"  current_balance   = {p.get('current_balance')}")
        print(f"  initial_capital   = {p.get('initial_capital')}")
        print(f"  daily_pnl         = {p.get('daily_pnl')}")
        print(f"  total_pnl         = {p.get('total_pnl')}")
        print(
            f"  is_trading_halted = {p.get('is_trading_halted')}  <-- circuit breaker"
        )
        print(f"  halt_reason       = {p.get('halt_reason')}")
    else:
        print("\n[PORTFOLIO] NONE FOUND  <-- would block everything")

    # 2) Open trades (concurrent + capital)
    open_tr = client.table("trades").select("*").eq("status", "open").execute()
    trades = open_tr.data or []
    deployed = 0.0
    print(f"\n[OPEN TRADES] count = {len(trades)} (max concurrent = 5)")
    for t in trades:
        try:
            val = float(t.get("entry_price") or 0) * float(t.get("quantity") or 0)
        except Exception:
            val = 0.0
        deployed += val
        print(
            f"  - {t.get('symbol'):12} qty={t.get('quantity')} entry={t.get('entry_price')} "
            f"value=${val:,.2f} opened_at={t.get('created_at') or t.get('opened_at')}"
        )
    print(
        f"  TOTAL deployed = ${deployed:,.2f}  (cap = $10,000; reject if available < $50)"
    )

    # 3) Closed trades — last opened ever
    last_closed = (
        client.table("trades")
        .select("symbol, created_at, closed_at, status")
        .order("created_at", desc=True)
        .limit(5)
        .execute()
    )
    print("\n[MOST RECENT TRADES (any status)]")
    for t in last_closed.data or []:
        print(
            f"  - {t.get('symbol'):12} status={t.get('status'):8} created={t.get('created_at')} closed={t.get('closed_at')}"
        )

    # 4) Watchlist
    wl = client.table("watchlist").select("*").eq("is_active", True).execute()
    print(f"\n[WATCHLIST] active = {len(wl.data or [])}")
    for w in (wl.data or [])[:20]:
        print(f"  - {w.get('symbol'):12} last_scanned={w.get('last_scanned_at')}")

    # 5) Pending entries (could trap everything)
    pe = client.table("pending_entries").select("*").execute()
    print(f"\n[PENDING ENTRIES] count = {len(pe.data or [])}")
    for e in (pe.data or [])[:20]:
        print(
            f"  - {e.get('symbol'):12} confirmed={e.get('confirmed')} expires={e.get('expires_at')} reason={e.get('trigger_reason')}"
        )

    # 6) Rejection reasons from system_alerts (trade_filter) last 45 days
    since = (datetime.now(UTC) - timedelta(days=45)).isoformat()
    try:
        alerts = (
            client.table("system_alerts")
            .select("title, message, created_at")
            .eq("category", "trade_filter")
            .gte("created_at", since)
            .order("created_at", desc=True)
            .limit(500)
            .execute()
        )
        rows = alerts.data or []
        print(f"\n[TRADE_FILTER ALERTS] last 45d = {len(rows)}")
        cnt: Counter[str] = Counter()
        for r in rows:
            title = (r.get("title") or "").split(":")[0]
            cnt[title] += 1
        for k, v in cnt.most_common(20):
            print(f"  {v:5}  {k}")
        print("  --- 10 most recent (full message) ---")
        for r in rows[:10]:
            print(
                f"  [{r.get('created_at')}] {r.get('title')}\n        {(r.get('message') or '')[:160]}"
            )
    except Exception as e:
        print(f"\n[TRADE_FILTER ALERTS] query failed: {e}")

    # 7) Workflow decision logs from app_logs (rejection_reason patterns)
    try:
        logs = (
            client.table("app_logs")
            .select("level, message, created_at")
            .eq("agent_name", "orchestrator.workflow")
            .gte("created_at", since)
            .order("created_at", desc=True)
            .limit(300)
            .execute()
        )
        rows = logs.data or []
        print(f"\n[orchestrator.workflow LOGS] last 45d sample = {len(rows)}")
        for r in rows[:25]:
            print(
                f"  [{r.get('created_at')}] {r.get('level'):7} {(r.get('message') or '')[:150]}"
            )
    except Exception as e:
        print(f"\n[workflow logs] query failed: {e}")

    print("\n" + "=" * 70)
    print("DONE")


if __name__ == "__main__":
    main()
