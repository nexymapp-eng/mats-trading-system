'use client';

import React, { useState, useEffect, useRef, useCallback, useMemo } from 'react';
import { usePortfolio } from '@/hooks/usePortfolio';
import { useRealtimeTrades } from '@/hooks/useRealtimeTrades';
import { useAgentStatus } from '@/hooks/useAgentStatus';
import { useAlerts } from '@/hooks/useAlerts';
import { useStatusSummary } from '@/hooks/useStatusSummary';
import { useEnhancedWatchlist } from '@/hooks/useEnhancedWatchlist';
import { useTradingControl } from '@/hooks/useTradingControl';
import { useSupabase } from '@/lib/supabase/context';
import { mapAgents, mapWatchlist, mapTrades, mapAlerts, mapPortfolio } from '@/lib/dashboard/adapter';
import { PAGE_META, HEAT_CAP, DAILY_LOSS_THRESHOLD, GEMMA_LIMIT } from '@/lib/dashboard/constants';
import type { PageId, TradeRowData, ReportFeedItemData } from '@/lib/dashboard/types';
import {
  OverviewPage,
  TradesPage,
  WatchlistPage,
  PerformancePage,
  ReportsPage,
  SystemPage,
  AlertsPage,
  BrokerDashPage,
} from './pages';
import { closeTrade, modifyTrade } from '@/lib/utils/tradeActions';
import { DirectionBadge, StatusBadge } from './widgets';

/* eslint-disable react-hooks/exhaustive-deps */

interface ToastItem {
  id: number;
  type: 'success' | 'warning' | 'error' | 'info';
  title: string;
  msg: string;
}

const NAV_SVG: Record<PageId, string> = {
  overview: `<svg class="nav-icon" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.6" d="M3 12l2-2m0 0l7-7 7 7M5 10v10a1 1 0 001 1h3m10-11l2 2m-2-2v10a1 1 0 01-1 1h-3m-6 0a1 1 0 001-1v-4a1 1 0 011-1h2a1 1 0 011 1v4a1 1 0 001 1m-6 0h6"/></svg>`,
  trades: `<svg class="nav-icon" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.6" d="M7 16V4m0 0L3 8m4-4l4 4m6 0v12m0 0l4-4m-4 4l-4-4"/></svg>`,
  watchlist: `<svg class="nav-icon" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.6" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z"/><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.6" d="M2.458 12C3.732 7.943 7.523 5 12 5c4.478 0 8.268 2.943 9.542 7-1.274 4.057-5.064 7-9.542 7-4.477 0-8.268-2.943-9.542-7z"/></svg>`,
  performance: `<svg class="nav-icon" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.6" d="M9 19v-6a2 2 0 00-2-2H5a2 2 0 00-2 2v6a2 2 0 002 2h2a2 2 0 002-2zm0 0V9a2 2 0 012-2h2a2 2 0 012 2v10m-6 0a2 2 0 002 2h2a2 2 0 002-2m0 0V5a2 2 0 012-2h2a2 2 0 012 2v14a2 2 0 01-2 2h-2a2 2 0 01-2-2z"/></svg>`,
  reports: `<svg class="nav-icon" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.6" d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"/></svg>`,
  system: `<svg class="nav-icon" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.6" d="M9 3H5a2 2 0 00-2 2v4m6-6h10a2 2 0 012 2v4M9 3v18m0 0h10a2 2 0 002-2V9M9 21H5a2 2 0 01-2-2V9m0 0h18"/></svg>`,
  broker: `<svg class="nav-icon" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.6" d="M13 10V3L4 14h7v7l9-11h-7z"/></svg>`,
  alerts: `<svg class="nav-icon" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.6" d="M15 17h5l-1.405-1.405A2.032 2.032 0 0118 14.158V11a6.002 6.002 0 00-4-5.659V5a2 2 0 10-4 0v.341C7.67 6.165 6 8.388 6 11v3.159c0 .538-.214 1.055-.595 1.436L4 17h5m6 0v1a3 3 0 11-6 0v-1m6 0H9"/></svg>`,
};

const NAV_GROUPS: { group: string; items: { id: PageId; label: string; badge?: 'open' | 'alert' }[] }[] = [
  {
    group: 'الرئيسية',
    items: [{ id: 'overview', label: 'نظرة عامة' }],
  },
  {
    group: 'التداول والتحليل',
    items: [
      { id: 'trades', label: 'الصفقات', badge: 'open' },
      { id: 'watchlist', label: 'المراقبة والشريعة' },
      { id: 'performance', label: 'الأداء' },
      { id: 'reports', label: 'التقارير' },
    ],
  },
  {
    group: 'النظام والوسيط',
    items: [
      { id: 'system', label: 'الوكلاء وصحة النظام' },
      { id: 'broker', label: 'الوسيط والتنفيذ الحي' },
      { id: 'alerts', label: 'التنبيهات', badge: 'alert' },
    ],
  },
];

export default function Dashboard() {
  // ── Data hooks ──
  const { portfolio } = usePortfolio();
  const { trades } = useRealtimeTrades();
  const { agents } = useAgentStatus();
  const { alerts, markAsRead, markAllAsRead } = useAlerts();
  const { status } = useStatusSummary();
  const { watchlist } = useEnhancedWatchlist();
  const {
    isPaused: manualTradingPaused,
    pauseReason: manualPauseReason,
    isLoading: tradingControlLoading,
    error: tradingControlError,
    pauseTrading,
    resumeTrading,
  } = useTradingControl();
  const supabase = useSupabase();

  // ── Mapped data (memoized to avoid re-renders) ──
  const agentsData = useMemo(() => mapAgents(agents), [agents]);
  const tradesData = useMemo(() => mapTrades(trades), [trades]);
  const alertsData = useMemo(() => mapAlerts(alerts), [alerts]);
  const priceMap = useMemo(() => {
    const m: Record<string, { price: number | null; chg: number | null }> = {};
    for (const w of watchlist) {
      m[w.symbol] = { price: w.currentPrice ?? null, chg: w.priceChangePct ?? null };
    }
    return m;
  }, [watchlist]);
  const watchlistData = useMemo(() => mapWatchlist(watchlist, priceMap), [watchlist, priceMap]);
  const cooldownCount = useMemo(() => watchlist.filter((w) => w.cooldown?.isBlocked).length, [watchlist]);
  const portfolioData = useMemo(() => mapPortfolio(portfolio, status, cooldownCount), [portfolio, status, cooldownCount]);
  const [reportsData, setReportsData] = useState<ReportFeedItemData[]>([]);

  // ── UI state ──
  const [page, setPage] = useState<PageId>('overview');
  const [islandOpen, setIslandOpen] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [drawerTrade, setDrawerTrade] = useState<TradeRowData | null>(null);
  const [modal, setModal] = useState<{ type: 'edit' | 'close'; trade: TradeRowData } | null>(null);
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const [cmdkOpen, setCmdkOpen] = useState(false);
  const [cmdkQuery, setCmdkQuery] = useState('');
  const [cmdkSel, setCmdkSel] = useState(0);

  // ── Filter state ──
  const [tradeFilter, setTradeFilter] = useState('all');
  const [tradeSearch, setTradeSearch] = useState('');
  const [wlSearch, setWlSearch] = useState('');
  const [reportFilter, setReportFilter] = useState('all');
  const [alertFilter, setAlertFilter] = useState('all');

  // ── Edit SL/TP form state ──
  const [editSL, setEditSL] = useState('');
  const [editTP, setEditTP] = useState('');

  // ── Add Asset modal state ──
  const [addAssetOpen, setAddAssetOpen] = useState(false);
  const [newSymbol, setNewSymbol] = useState('');
  const [newType, setNewType] = useState<'crypto' | 'stock'>('crypto');
  const [newName, setNewName] = useState('');
  const [addAssetLoading, setAddAssetLoading] = useState(false);

  const toastIdRef = useRef(0);
  const cmdkItemsRef = useRef<{ type: 'page' | 'symbol'; id: string; label: string; sub: string }[]>([]);

  // ── Toast ──
  const toast = useCallback((type: ToastItem['type'], title: string, msg: string) => {
    const id = ++toastIdRef.current;
    setToasts((prev) => [...prev, { id, type, title, msg }]);
    setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, 5200);
  }, []);

  // ── Fetch reports feed (technical + sentiment + shariah) ──
  useEffect(() => {
    if (!supabase) return;
    let cancelled = false;
    (async () => {
      try {
        const [tech, sent, shariah] = await Promise.all([
          supabase.from('technical_reports').select('symbol,created_at,rsi,adx,direction,confidence,pattern_score,trend_strength').order('created_at', { ascending: false }).limit(8),
          supabase.from('sentiment_reports').select('symbol,created_at,sentiment,sentiment_score,news_count,avg_credibility,confidence').order('created_at', { ascending: false }).limit(8),
          supabase.from('shariah_classifications').select('symbol,shariah_last_checked,status,classification_method,confidence,created_at').order('created_at', { ascending: false }).limit(6),
        ]);
        if (cancelled) return;
        const items: ReportFeedItemData[] = [];
        for (const r of tech.data || []) {
          items.push({
            time: timeAgoAr(r.created_at),
            symbol: r.symbol,
            kind: 'technical',
            rsi: r.rsi,
            adx: r.adx,
            pattern: r.pattern_score != null ? `${r.pattern_score >= 0 ? '+' : ''}${r.pattern_score.toFixed(2)}` : '—',
            trend: trendLabel(r.adx),
            direction: r.direction,
            confidence: r.confidence,
            action: r.direction === 'bullish' && r.confidence >= 62 && r.adx >= 12 ? '✅ صفقة محتملة' : r.adx < 12 ? 'HOLD — ADX أقل من 12' : 'HOLD — دون الحد الأدنى',
          });
        }
        for (const r of sent.data || []) {
          items.push({
            time: timeAgoAr(r.created_at),
            symbol: r.symbol,
            kind: 'sentiment',
            score: r.sentiment_score,
            label: r.sentiment,
            news: r.news_count,
            credibility: r.avg_credibility,
            confidence: r.confidence,
            action: '—',
          });
        }
        for (const r of shariah.data || []) {
          items.push({
            time: timeAgoAr(r.shariah_last_checked || r.created_at),
            symbol: r.symbol,
            kind: 'shariah',
            status: r.status,
            method: shariahMethodLabel(r.classification_method),
            confidence: r.confidence,
            action: r.status === 'halal' ? '✅ مسموح' : '⛔ محجوب',
          });
        }
        // preserve insertion order (already DB-sorted by created_at desc)
        setReportsData(items.slice(0, 15));
      } catch {
        // silent
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [supabase]);

  // ── Welcome toast ──
  useEffect(() => {
    const t = setTimeout(() => {
      const running = agentsData.filter((a) => a.status === 'running').length;
      toast('info', 'مرحباً بك في MATS', `النظام يعمل — ${running}/${agentsData.length} وكلاء نشطة، حرارة المحفظة ${portfolioData.heatPct}%`);
    }, 1200);
    return () => clearTimeout(t);
  }, []);

  // ── Open trade drawer ──
  const openTradeDrawer = useCallback(
    (id: string) => {
      const t = tradesData.find((x) => x.id === id);
      if (t) setDrawerTrade(t);
    },
    [tradesData],
  );

  const closeDrawer = useCallback(() => setDrawerTrade(null), []);

  // ── Edit SL/TP ──
  const openEditSLTP = useCallback(
    (id: string) => {
      const t = tradesData.find((x) => x.id === id);
      if (t) {
        setEditSL(t.sl != null ? String(t.sl) : '');
        setEditTP(t.tp1 != null ? String(t.tp1) : '');
        setModal({ type: 'edit', trade: t });
      }
    },
    [tradesData],
  );

  const saveSLTP = useCallback(async () => {
    if (!modal) return;
    const t = modal.trade;
    const slTrimmed = editSL.trim();
    const tpTrimmed = editTP.trim();

    if (!slTrimmed && !tpTrimmed) {
      toast('error', 'خطأ', 'يرجى إدخال قيمة واحدة على الأقل لـ SL أو TP');
      return;
    }

    const decimalRegex = /^\d+(\.\d+)?$/;

    if (slTrimmed) {
      if (!decimalRegex.test(slTrimmed)) {
        toast('error', 'خطأ', 'صيغة Stop Loss غير صالحة');
        return;
      }
      const slVal = Number(slTrimmed);
      if (slVal <= 0) {
        toast('error', 'خطأ', 'يجب أن يكون Stop Loss أكبر من صفر');
        return;
      }
    }

    if (tpTrimmed) {
      if (!decimalRegex.test(tpTrimmed)) {
        toast('error', 'خطأ', 'صيغة Take Profit غير صالحة');
        return;
      }
      const tpVal = Number(tpTrimmed);
      if (tpVal <= 0) {
        toast('error', 'خطأ', 'يجب أن يكون Take Profit أكبر من صفر');
        return;
      }
    }

    try {
      await modifyTrade(t.id, slTrimmed || null, tpTrimmed || null, 'تعديل يدوي من لوحة التحكم', t.version ?? null);
      toast('success', 'تم الحفظ', `تم تحديث مستويات ${t.symbol}`);
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : 'تعذر تعديل الصفقة';
      toast('error', 'فشل', msg);
    }
    setModal(null);
  }, [modal, editSL, editTP, toast]);

  // ── Close trade ──
  const openCloseConfirm = useCallback(
    (id: string) => {
      const t = tradesData.find((x) => x.id === id);
      if (t) setModal({ type: 'close', trade: t });
    },
    [tradesData],
  );

  const confirmClose = useCallback(async () => {
    if (!modal) return;
    const t = modal.trade;
    try {
      await closeTrade(t.id);
      toast('warning', 'أُغلقت الصفقة يدوياً', `${t.symbol} — بدأت فترة تبريد 4 ساعات`);
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : 'تعذر إغلاق الصفقة';
      toast('error', 'فشل', msg);
    }
    setModal(null);
  }, [modal, toast]);

  const toggleTradingEntries = useCallback(async () => {
    try {
      if (manualTradingPaused) {
        await resumeTrading();
        toast('success', 'تم تشغيل بدء الصفقات', 'الوكلاء يستطيعون فتح صفقات جديدة وفق قواعد المخاطر');
      } else {
        await pauseTrading();
        toast('warning', 'تم إيقاف بدء الصفقات', 'الصفقات المفتوحة ستبقى تحت المراقبة والإدارة');
      }
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : 'تعذر تغيير حالة بدء الصفقات';
      toast('error', 'فشل التحكم اليدوي', msg);
    }
  }, [manualTradingPaused, pauseTrading, resumeTrading, toast]);

  // ── Watchlist remove ──
  const removeFromWatchlist = useCallback(
    async (symbol: string) => {
      try {
        const res = await fetch(`/api/mats/watchlist/${symbol}`, { method: 'DELETE' });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        toast('info', 'أُزيل الأصل', `${symbol} أُزيل من قائمة المراقبة`);
      } catch {
        toast('error', 'فشل', 'تعذر إزالة الأصل');
      }
    },
    [toast],
  );

  // ── Watchlist add ──
  const openAddAsset = useCallback(() => {
    setNewSymbol('');
    setNewType('crypto');
    setNewName('');
    setAddAssetOpen(true);
  }, []);

  const saveNewAsset = useCallback(async () => {
    const sym = newSymbol.trim().toUpperCase();
    if (!sym) { toast('error', 'خطأ', 'أدخل رمز الأصل أولاً'); return; }
    setAddAssetLoading(true);
    try {
      const res = await fetch('/api/mats/watchlist/add', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ symbol: sym, asset_type: newType, name: newName.trim() || sym }),
      });
      if (!res.ok) {
        const err = await res.json();
        throw new Error(err.error?.message || err.detail || 'فشل الإضافة');
      }
      toast('success', 'أُضيف للمراقبة', `${sym} — محجوب افتراضياً حتى يُصنَّف شرعياً`);
      setAddAssetOpen(false);
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : 'تعذر الإضافة';
      toast('error', 'فشل', msg);
    } finally {
      setAddAssetLoading(false);
    }
  }, [newSymbol, newType, newName, toast]);

  // ── Toggle alert read ──
  const toggleAlertRead = useCallback(
    (id: string) => {
      markAsRead(id);
    },
    [markAsRead],
  );

  // ── Command palette ──
  const cmdkItems = React.useMemo(() => {
    const q = cmdkQuery.toUpperCase().trim();
    const pages = NAV_GROUPS.flatMap((g) => g.items).map((p) => ({ type: 'page' as const, id: p.id, label: p.label, sub: 'صفحة' }));
    const symbols = watchlistData.map((w) => ({ type: 'symbol' as const, id: w.symbol, label: w.symbol, sub: w.name }));
    const filtered = [
      ...pages.filter((p) => !q || p.label.toUpperCase().includes(q) || p.id.toUpperCase().includes(q)),
      ...symbols.filter((s) => !q || s.id.toUpperCase().includes(q) || s.sub.toUpperCase().includes(q)),
    ];
    return filtered.slice(0, 10);
  }, [cmdkQuery, watchlistData]);

  cmdkItemsRef.current = cmdkItems;

  const cmdkGo = useCallback(
    (i: number) => {
      const item = cmdkItemsRef.current[i];
      if (!item) return;
      setCmdkOpen(false);
      setCmdkQuery('');
      if (item.type === 'page') {
        setPage(item.id as PageId);
      } else {
        const openTrade = tradesData.find((t) => t.symbol === item.id && t.status === 'open');
        if (openTrade) {
          setPage('trades');
          setTimeout(() => openTradeDrawer(openTrade.id), 300);
        } else {
          setPage('watchlist');
          setTimeout(() => setWlSearch(item.id), 200);
        }
      }
    },
    [tradesData, openTradeDrawer],
  );

  // ── Keyboard shortcuts ──
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key === 'k') {
        e.preventDefault();
        setCmdkOpen(true);
        setCmdkQuery('');
        setCmdkSel(0);
        return;
      }
      if (e.key === 'Escape') {
        setCmdkOpen(false);
        setDrawerTrade(null);
        setModal(null);
        return;
      }
      if (cmdkOpen) {
        if (e.key === 'ArrowDown') {
          e.preventDefault();
          setCmdkSel((s) => Math.min(s + 1, cmdkItemsRef.current.length - 1));
        } else if (e.key === 'ArrowUp') {
          e.preventDefault();
          setCmdkSel((s) => Math.max(s - 1, 0));
        } else if (e.key === 'Enter') {
          e.preventDefault();
          cmdkGo(cmdkSel);
        }
      }
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, [cmdkOpen, cmdkSel, cmdkGo]);

  // ── Theme toggle ──
  const toggleTheme = useCallback(() => {
    const current = document.documentElement.getAttribute('data-theme');
    document.documentElement.setAttribute('data-theme', current === 'light' ? 'dark' : 'light');
  }, []);

  // ── Island state ──
  const islandState =
    portfolioData.circuitBreaker || portfolioData.heatPct >= HEAT_CAP * 0.9
      ? 'halt'
      : manualTradingPaused
      ? 'pause'
      : portfolioData.heatPct >= HEAT_CAP * 0.6
      ? 'warn'
      : 'safe';

  const openCount = tradesData.filter((t) => t.status === 'open').length;
  const unreadAlerts = alertsData.filter((a) => !a.read).length;

  const meta = PAGE_META[page];

  return (
    <>
      {/* Aurora backdrop */}
      <div className="aurora">
        <div className="blob blob-1" />
        <div className="blob blob-2" />
        <div className="blob blob-3" />
        <div className="blob blob-4" />
      </div>

      {/* Sidebar overlay (mobile) */}
      <div className={`sidebar-overlay${sidebarOpen ? ' open' : ''}`} onClick={() => setSidebarOpen(false)} />

      {/* App shell */}
      <div className="app">
        {/* Sidebar */}
        <aside className={`sidebar glass${sidebarOpen ? ' open' : ''}`} id="sidebar">
          <div className="brand">
            <div className="brand-row">
              <div className="brand-mark">M</div>
              <div>
                <div className="brand-name">MATS</div>
                <div className="brand-sub">نظام التداول متعدد الوكلاء</div>
              </div>
            </div>
          </div>
          <nav className="nav">
            {NAV_GROUPS.map((g) => (
              <div key={g.group} className="nav-group">
                <div className="nav-group-title">{g.group}</div>
                {g.items.map((item) => (
                  <a
                    key={item.id}
                    className={`nav-item${page === item.id ? ' active' : ''}`}
                    onClick={() => {
                      setPage(item.id);
                      setSidebarOpen(false);
                    }}
                  >
                    <span dangerouslySetInnerHTML={{ __html: NAV_SVG[item.id] }} />
                    <span>{item.label}</span>
                    {item.badge === 'open' && openCount > 0 && <span className="nav-badge mint">{openCount}</span>}
                    {item.badge === 'alert' && unreadAlerts > 0 && <span className="nav-badge amber">{unreadAlerts}</span>}
                  </a>
                ))}
              </div>
            ))}
          </nav>
          <div className="sidebar-foot">
            <div className="foot-row">
              <span className={`dot ${islandState === 'safe' ? 'dot-mint dot-pulse' : islandState === 'warn' ? 'dot-amber' : 'dot-coral'}`} />
              <span>{islandState === 'safe' ? `جميع الوكلاء تعمل (${agentsData.length}/${agentsData.length})` : islandState === 'warn' ? 'تحذير — حرارة مرتفعة' : islandState === 'pause' ? 'بدء الصفقات متوقف يدوياً' : 'قاطع الدائرة مُفعَّل ⛔'}</span>
            </div>
            <div className="foot-row">
              <span className="dot dot-mint" />
              <span>Paper Trading · {money(portfolioData.initial)} رأس المال</span>
            </div>
          </div>
        </aside>

        {/* Main column */}
        <div className="main-col">
          {/* Dynamic Island */}
          <div className="island-dock">
            <div className={`island glass-island ${islandState}${islandOpen ? ' open' : ''}`} id="island" onClick={() => setIslandOpen((o) => !o)}>
              <div className="island-ring" />
              <div className="island-row">
                <span className="island-item">
                  <span className={`dot ${islandState === 'safe' ? 'dot-mint dot-pulse' : islandState === 'warn' || islandState === 'pause' ? 'dot-amber' : 'dot-coral'}`} />
                  {portfolioData.circuitBreaker ? 'قاطع الدائرة مُفعَّل' : manualTradingPaused ? 'بدء الصفقات متوقف يدوياً' : 'قاطع الدائرة آمن'}
                </span>
                <span className="island-sep" />
                <span className="island-item">حرارة المحفظة <b id="islHeat">{portfolioData.heatPct}%</b></span>
                <span className="island-sep" />
                <span className="island-item">المُوظَّف <b id="islDeployed">${portfolioData.deployed.toLocaleString('en-US')}</b></span>
                <span className="island-sep" />
                <span className="island-item mono" id="islClock"><Clock /></span>
              </div>
              {islandOpen && (
                <div className="island-expand" id="islandExpand" onClick={(e) => e.stopPropagation()}>
                  <div style={{ display: 'flex', gap: '18px', alignItems: 'center', flexWrap: 'wrap' }}>
                    <HeatRingSVG pctVal={portfolioData.heatPct} cap={HEAT_CAP} size={84} stroke={8} />
                    <div style={{ flex: 1, minWidth: '180px', display: 'flex', flexDirection: 'column', gap: '8px' }}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '11px', color: '#b4bacb' }}>
                        <span>ربح/خسارة اليوم</span>
                        <b style={{ fontFamily: 'var(--mono)', color: portfolioData.dailyPnl >= 0 ? '#2fd9a6' : '#ff6b6b' }}>{money(portfolioData.dailyPnl)}</b>
                      </div>
                      <div className="prog" style={{ background: 'rgba(255,255,255,0.12)' }}>
                        <div className="prog-fill" style={{ width: `${Math.min(Math.abs(portfolioData.dailyPnl / DAILY_LOSS_THRESHOLD) * 100, 100)}%`, background: portfolioData.dailyPnl >= 0 ? '#2fd9a6' : '#ff6b6b' }} />
                      </div>
                      <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '11px', color: '#b4bacb' }}>
                        <span>حد قاطع الدائرة اليومي</span>
                        <b style={{ fontFamily: 'var(--mono)', color: '#eef1f8' }}>{money(DAILY_LOSS_THRESHOLD)}</b>
                      </div>
                      <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '11px', color: '#b4bacb' }}>
                        <span>الصفقات المفتوحة</span>
                        <b style={{ fontFamily: 'var(--mono)', color: '#eef1f8' }}>{portfolioData.openPositions} / {portfolioData.maxPositions}</b>
                      </div>
                      <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '11px', color: '#b4bacb' }}>
                        <span>فترات تبريد نشطة</span>
                        <b style={{ fontFamily: 'var(--mono)', color: '#eef1f8' }}>{portfolioData.activeCooldowns}</b>
                      </div>
                      <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '11px', color: '#b4bacb' }}>
                        <span>بدء الصفقات</span>
                        <b style={{ fontFamily: 'var(--mono)', color: manualTradingPaused ? '#ffb84d' : '#2fd9a6' }}>
                          {manualTradingPaused ? 'متوقف يدوياً' : 'مسموح'}
                        </b>
                      </div>
                    </div>
                  </div>
                  <div style={{ fontSize: '10.5px', color: '#8890a4', marginTop: '12px', lineHeight: '1.6' }}>
                    قاطع الدائرة يختلف عن الإيقاف اليدوي: القاطع حماية تلقائية، أما الإيقاف اليدوي فيمنع فتح صفقات جديدة فقط.
                    {manualTradingPaused && manualPauseReason ? ` السبب: ${manualPauseReason}` : ''}
                  </div>
                </div>
              )}
            </div>
          </div>

          {/* Topbar */}
          <header className="topbar glass">
            <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
              <button className="hamburger" onClick={() => setSidebarOpen((o) => !o)}>
                <svg width="16" height="16" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M4 6h16M4 12h16M4 18h16"/></svg>
              </button>
              <div>
                <div className="page-title" id="pageTitle">{meta.title}</div>
                <div className="page-sub" id="pageSub">{meta.sub}</div>
              </div>
            </div>
            <div className="topbar-right">
              <button
                className={`btn btn-sm ${manualTradingPaused ? 'btn-primary' : 'btn-warning'}`}
                onClick={toggleTradingEntries}
                disabled={tradingControlLoading}
                title={manualTradingPaused ? 'تشغيل بدء الصفقات الجديدة' : 'إيقاف بدء الصفقات الجديدة'}
              >
                {tradingControlLoading ? '...' : manualTradingPaused ? 'تشغيل بدء الصفقات' : 'إيقاف بدء الصفقات'}
              </button>
              <button className="search-btn" onClick={() => setCmdkOpen(true)}>
                <svg width="14" height="14" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M21 21l-4.35-4.35M17 10.5a6.5 6.5 0 11-13 0 6.5 6.5 0 0113 0z"/></svg>
                <span className="hide-mobile">بحث سريع…</span>
                <span className="kbd">⌘K</span>
              </button>
              {tradingControlError && <span className="control-error">فشل آخر أمر</span>}
              <MarketPill />
              <span className="clock mono" id="clock"><Clock /></span>
              <button className="theme-btn" onClick={toggleTheme} title="تبديل الوضع الفاتح/الداكن" aria-label="تبديل المظهر">
                <svg className="moon" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth="1.8" d="M20.354 15.354A9 9 0 018.646 3.646 9.003 9.003 0 1020.354 15.354z"/></svg>
                <svg className="sun" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth="1.8" d="M12 3v1m0 16v1m9-9h-1M4 12H3m15.364 6.364l-.707-.707M6.343 6.343l-.707-.707m12.728 0l-.707.707M6.343 17.657l-.707.707M16 12a4 4 0 11-8 0 4 4 0 018 0z"/></svg>
              </button>
            </div>
          </header>

          {/* Content */}
          <div className="content">
            {page === 'overview' && (
              <OverviewPage
                portfolio={portfolioData}
                watchlist={watchlistData}
                trades={tradesData}
                agents={agentsData}
                reports={reportsData}
                alerts={alertsData}
                onOpenTrade={openTradeDrawer}
              />
            )}
            {page === 'trades' && (
              <TradesPage
                portfolio={portfolioData}
                trades={tradesData}
                filter={tradeFilter}
                setFilter={setTradeFilter}
                search={tradeSearch}
                setSearch={setTradeSearch}
                onOpenTrade={openTradeDrawer}
                onEdit={openEditSLTP}
                onClose={openCloseConfirm}
              />
            )}
            {page === 'watchlist' && (
              <WatchlistPage
                watchlist={watchlistData}
                search={wlSearch}
                setSearch={setWlSearch}
                onAdd={openAddAsset}
                onRemove={removeFromWatchlist}
              />
            )}
            {page === 'performance' && (
              <PerformancePage portfolio={portfolioData} trades={tradesData} onOpenTrade={openTradeDrawer} />
            )}
            {page === 'reports' && <ReportsPage reports={reportsData} filter={reportFilter} setFilter={setReportFilter} />}
            {page === 'system' && (
              <SystemPage
                agents={agentsData}
                gemmaCalls={status?.gemmaCallsToday ?? 0}
                gemmaLimit={status?.gemmaLimit ?? GEMMA_LIMIT}
                tradesToday={status?.tradesToday ?? 0}
                allHealthy={status?.allHealthy ?? true}
                nextScanSeconds={status?.nextScanSeconds ?? 0}
                lastScanTime={status?.lastScanTime ?? null}
              />
            )}
            {page === 'broker' && <BrokerDashPage />}
            {page === 'alerts' && (
              <AlertsPage
                alerts={alertsData}
                filter={alertFilter}
                setFilter={setAlertFilter}
                onMarkAllRead={markAllAsRead}
                onToggleRead={toggleAlertRead}
              />
            )}
          </div>
        </div>
      </div>

      {/* Trade Drawer */}
      {drawerTrade && (
        <>
          <div className="overlay open" id="drawerOverlay" onClick={closeDrawer} />
          <div className="drawer glass-deep open" id="tradeDrawer">
            <TradeDrawerContent
              t={drawerTrade}
              onClose={closeDrawer}
              onEdit={() => {
                const id = drawerTrade.id;
                closeDrawer();
                setTimeout(() => openEditSLTP(id), 350);
              }}
              onCloseTrade={() => {
                const id = drawerTrade.id;
                closeDrawer();
                setTimeout(() => openCloseConfirm(id), 350);
              }}
            />
          </div>
        </>
      )}

      {/* Modal */}
      {modal && (
        <div className="modal-back open" id="modalBack" onClick={() => setModal(null)}>
          <div className="modal glass-deep" id="modalBody" onClick={(e) => e.stopPropagation()}>
            {modal.type === 'edit' ? (
              <>
                <div className="modal-title">تعديل SL / TP — {modal.trade.symbol}</div>
                <div className="modal-sub">تحديث مباشر (UPDATE) عبر PATCH /trades/{modal.trade.id}/modify</div>
                <div className="field">
                  <label>وقف الخسارة (SL)</label>
                  <input className="input" type="number" step="any" value={editSL} onChange={(e) => setEditSL(e.target.value)} />
                </div>
                <div className="field">
                  <label>الهدف 1 (TP1)</label>
                  <input className="input" type="number" step="any" value={editTP} onChange={(e) => setEditTP(e.target.value)} />
                </div>
                <div className="btn-row">
                  <button className="btn btn-primary" onClick={saveSLTP}>
                    حفظ
                  </button>
                  <button className="btn btn-ghost" onClick={() => setModal(null)}>
                    إلغاء
                  </button>
                </div>
              </>
            ) : (
              <>
                <div className="modal-title">إغلاق الصفقة يدوياً؟</div>
                <div className="modal-sub">
                  {modal.trade.symbol} · سعر حالي {fmtPriceLive(modal.trade.current)} · ربح/خسارة {money(modal.trade.pnl)}
                </div>
                <div className="btn-row">
                  <button className="btn btn-danger" onClick={confirmClose}>
                    تأكيد الإغلاق
                  </button>
                  <button className="btn btn-ghost" onClick={() => setModal(null)}>
                    إلغاء
                  </button>
                </div>
              </>
            )}
          </div>
        </div>
      )}

      {/* Toasts */}
      <div className="toast-root" id="toastRoot">
        {toasts.map((t) => {
          const colorMap = { success: 'mint', warning: 'amber', error: 'coral', info: 'azure' } as const;
          const iconMap = { success: '✅', warning: '⚠️', error: '⛔', info: 'ℹ️' } as const;
          const color = colorMap[t.type];
          return (
            <div key={t.id} className={`toast glass-deep tint-${color}`}>
              <div className="toast-icon">{iconMap[t.type]}</div>
              <div style={{ flex: 1 }}>
                <div className="toast-title">{t.title}</div>
                <div className="toast-msg">{t.msg}</div>
              </div>
              <button className="drawer-close" style={{ fontSize: '14px' }} onClick={() => setToasts((prev) => prev.filter((x) => x.id !== t.id))}>
                ✕
              </button>
              <i className="toast-bar" />
            </div>
          );
        })}
      </div>

      {/* Add Asset Modal */}
      {addAssetOpen && (
        <div className="modal-back open" onClick={() => setAddAssetOpen(false)}>
          <div className="modal glass-deep" onClick={(e) => e.stopPropagation()}>
            <div className="modal-title">إضافة أصل لقائمة المراقبة</div>
            <div className="modal-sub">يبدأ الأصل الجديد بحالة «غير مصنَّف» ومحجوب حتى الفحص الشرعي</div>
            <div className="field">
              <label>الرمز</label>
              <input className="input mono" placeholder="مثال: XRPUSDT" value={newSymbol} onChange={(e) => setNewSymbol(e.target.value)} />
            </div>
            <div className="field">
              <label>النوع</label>
              <select className="select" value={newType} onChange={(e) => setNewType(e.target.value as 'crypto' | 'stock')}>
                <option value="crypto">عملة رقمية</option>
                <option value="stock">سهم</option>
              </select>
            </div>
            <div className="field">
              <label>الاسم</label>
              <input className="input" placeholder="مثال: Ripple" value={newName} onChange={(e) => setNewName(e.target.value)} />
            </div>
            <div className="btn-row">
              <button className="btn btn-primary" onClick={saveNewAsset} disabled={addAssetLoading}>
                {addAssetLoading ? '...' : 'إضافة'}
              </button>
              <button className="btn btn-ghost" onClick={() => setAddAssetOpen(false)}>إلغاء</button>
            </div>
          </div>
        </div>
      )}

      {/* Command Palette */}
      {cmdkOpen && (
        <div className="cmdk-back open" id="cmdkBack" onClick={() => setCmdkOpen(false)}>
          <div className="cmdk glass-deep" onClick={(e) => e.stopPropagation()}>
            <div className="cmdk-input-wrap">
              <svg fill="none" viewBox="0 0 24 24" stroke="currentColor"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M21 21l-4.35-4.35M17 10.5a6.5 6.5 0 11-13 0 6.5 6.5 0 0113 0z"/></svg>
              <input
                className="cmdk-input"
                id="cmdkInput"
                placeholder="ابحث عن صفحة أو رمز… (BTCUSDT, الصفقات, التبريد...)"
                value={cmdkQuery}
                onChange={(e) => {
                  setCmdkQuery(e.target.value);
                  setCmdkSel(0);
                }}
                autoFocus
              />
              <span className="kbd">Esc</span>
            </div>
            <div className="cmdk-list" id="cmdkList">
              {cmdkItems.length > 0 ? (
                cmdkItems.map((item, i) => (
                  <div
                    key={i}
                    className={`cmdk-item${i === cmdkSel ? ' sel' : ''}`}
                    onClick={() => cmdkGo(i)}
                  >
                    <div className="cmdk-item-icon">{item.type === 'page' ? '📄' : '💠'}</div>
                    <div>
                      <div className="cmdk-item-title">{item.label}</div>
                      <div className="cmdk-item-sub">{item.sub}</div>
                    </div>
                  </div>
                ))
              ) : (
                <div className="cmdk-empty">لا نتائج</div>
              )}
            </div>
          </div>
        </div>
      )}
    </>
  );
}

// ── Clock (isolated to avoid re-rendering the whole dashboard every second) ──
const Clock = React.memo(function Clock() {
  const [time, setTime] = useState(() => new Date().toLocaleTimeString('ar-EG', { hour12: false }));
  useEffect(() => {
    const tick = () => setTime(new Date().toLocaleTimeString('ar-EG', { hour12: false }));
    const interval = setInterval(tick, 1000);
    return () => clearInterval(interval);
  }, []);
  return <>{time}</>;
});

// ── Market Pill (isolated clock-derived state) ──
const isUSMarketOpen = (now: Date = new Date()): boolean => {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: 'America/New_York',
    weekday: 'short',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).formatToParts(now);
  const get = (type: string) => parts.find((p) => p.type === type)?.value ?? '';
  const weekday = get('weekday');
  if (weekday === 'Sat' || weekday === 'Sun') return false;
  let h = parseInt(get('hour'), 10);
  if (h === 24) h = 0;
  const m = parseInt(get('minute'), 10);
  const minutes = h * 60 + m;
  return minutes >= 9 * 60 + 30 && minutes < 16 * 60;
};

const MarketPill = React.memo(function MarketPill() {
  const [open, setOpen] = useState(() => isUSMarketOpen());
  useEffect(() => {
    const tick = () => setOpen(isUSMarketOpen());
    const interval = setInterval(tick, 60000);
    return () => clearInterval(interval);
  }, []);
  return (
    <span className={`market-pill ${open ? 'market-open' : 'market-closed'}`} id="marketPill">
      {open ? '🇺🇸 أسواق الأسهم مفتوحة' : '🇺🇸 أسهم مغلقة · عملات رقمية 24/7'}
    </span>
  );
});

// ── Trade Drawer Content ────────────────────────────────────────
function TradeDrawerContent({
  t,
  onClose,
  onEdit,
  onCloseTrade,
}: {
  t: TradeRowData;
  onClose: () => void;
  onEdit: () => void;
  onCloseTrade: () => void;
}) {
  const isOpen = t.status === 'open';
  return (
    <>
      <button className="drawer-close" onClick={onClose}>
        ✕
      </button>
      {/* Header */}
      <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '6px', paddingLeft: '36px', flexWrap: 'wrap' }}>
        <span className="mono" style={{ fontSize: '19px', fontWeight: 700 }}>
          {t.symbol}
        </span>
        <DirectionBadge dir={t.direction} />
        {isOpen ? <StatusBadge status="open" /> : <span className="badge badge-gray">{closeReasonLabelAr(t.closeReason)}</span>}
        <span className="mono" style={{ fontSize: '11px', color: 'var(--muted)' }}>
          {t.id} · {t.type}
        </span>
      </div>

      {/* ── قسم 1: المعلومات الأساسية ── */}
      <div className="drawer-sec">
        <div className="drawer-sec-title">المعلومات الأساسية</div>
        <div className="kv-grid">
          <div className="kv">
            <div className="kv-label">سعر الدخول</div>
            <div className="kv-val mono">{fmtP(t.entry)}</div>
          </div>
          <div className="kv">
            <div className="kv-label">{isOpen ? 'السعر الحالي' : 'سعر الخروج'}</div>
            <div className="kv-val mono">{fmtP(t.current)}</div>
          </div>
          <div className="kv">
            <div className="kv-label">الكمية</div>
            <div className="kv-val mono">{t.qty}</div>
          </div>
          <div className="kv">
            <div className="kv-label">المبلغ الموظَّف</div>
            <div className="kv-val mono text-azure" style={{ fontWeight: 700 }}>{money(t.risk?.size)}</div>
          </div>
          <div className="kv">
            <div className="kv-label">الربح/الخسارة</div>
            <div className={`kv-val mono ${pnlCls(isOpen ? null : t.pnl)}`} style={{ fontWeight: 600 }}>
              {isOpen
                ? (t.current != null ? money((t.current - t.entry) * t.qty) : '—')
                : money(t.pnl)}{' '}
              <span style={{ fontSize: '11px' }}>
                ({isOpen
                  ? (t.current != null ? pctAr(((t.current - t.entry) / t.entry) * 100, 2) : '—')
                  : pctAr(t.pnlPct, 2)})
              </span>
            </div>
          </div>
          <div className="kv">
            <div className="kv-label">نتيجة القرار</div>
            <div className="kv-val mono">{t.score} <span style={{ color: 'var(--muted)' }}>/ 100</span></div>
          </div>
          <div className="kv">
            <div className="kv-label">R:R</div>
            <div className="kv-val mono">{t.rr != null ? t.rr.toFixed(2) : '—'}</div>
          </div>
          <div className="kv">
            <div className="kv-label">فُتحت</div>
            <div className="kv-val" style={{ fontSize: '12px' }}>{t.opened}</div>
          </div>
          {!isOpen && (
            <div className="kv">
              <div className="kv-label">أُغلقت</div>
              <div className="kv-val" style={{ fontSize: '12px' }}>{t.closedAt || '—'}</div>
            </div>
          )}
          {t.regime && (
            <div className="kv">
              <div className="kv-label">نظام السوق</div>
              <div className="kv-val">{t.regime}</div>
            </div>
          )}
          {t.pattern && (
            <div className="kv">
              <div className="kv-label">نمط الشموع</div>
              <div className="kv-val">{t.pattern}</div>
            </div>
          )}
        </div>
      </div>

      {/* ── قسم 2: وقف الخسارة والأهداف ── */}
      <div className="drawer-sec">
        <div className="drawer-sec-title">🛡️ وقف الخسارة والأهداف الجزئية</div>
        <div className="kv-grid">
          <div className="kv">
            <div className="kv-label">وقف الخسارة الحالي</div>
            <div className="kv-val mono text-coral">{fmtP(t.sl)}</div>
          </div>
          <div className="kv">
            <div className="kv-label">وقف الخسارة الأصلي</div>
            <div className="kv-val mono" style={{ color: 'var(--muted)' }}>
              {fmtP(t.slOriginal ?? null)}
            </div>
          </div>
          <div className="kv">
            <div className="kv-label">VWAP</div>
            <div className="kv-val mono">{t.vwap || '—'}</div>
          </div>
          <div className="kv">
            <div className="kv-label">إشارة VWAP</div>
            <div className="kv-val">{t.vwapSignal || '—'}</div>
          </div>
        </div>
        <div className="mini-badges" style={{ marginTop: '10px' }}>
          <span className={`badge ${t.tp1Hit ? 'badge-mint' : 'badge-gray'}`}>
            TP1 {t.tp1Hit ? '✓ تحقق' : fmtP(t.tp1)}
          </span>
          <span className={`badge ${t.tp2Hit ? 'badge-mint' : 'badge-gray'}`}>
            TP2 {t.tp2Hit ? '✓ تحقق' : fmtP(t.tp2 ?? null)}
          </span>
          <span className="badge badge-gray">
            TP3 {fmtP(t.tp3 ?? null)}
          </span>
          {t.mtfAligned != null && (
            <span className={`badge ${t.mtfAligned ? 'badge-mint' : 'badge-amber'}`}>
              MTF {t.mtfAligned ? '✓ متوافق' : '✗ غير متوافق'}
            </span>
          )}
        </div>
        {t.mtf && (
          <div style={{ display: 'flex', gap: '8px', marginTop: '8px', flexWrap: 'wrap' }}>
            <span className="badge badge-gray">M15: {t.mtf.m15}</span>
            <span className="badge badge-gray">H1: {t.mtf.h1}</span>
            <span className="badge badge-gray">H4: {t.mtf.h4}</span>
          </div>
        )}
      </div>

      {/* ── قسم 3: التحليل الفني ── */}
      <div className="drawer-sec">
        <div className="drawer-sec-title">📈 الإشارة الفنية</div>
        <div className="kv-grid">
          <div className="kv">
            <div className="kv-label">RSI</div>
            <div className="kv-val mono">{t.technical.rsi ?? '—'}</div>
          </div>
          <div className="kv">
            <div className="kv-label">ADX</div>
            <div className="kv-val mono">{t.technical.adx ?? '—'}</div>
          </div>
          <div className="kv">
            <div className="kv-label">MACD</div>
            <div className="kv-val">{t.technical.macd}</div>
          </div>
          <div className="kv">
            <div className="kv-label">الاتجاه</div>
            <div className="kv-val">{t.technical.trend}</div>
          </div>
          <div className="kv">
            <div className="kv-label">EMA-9</div>
            <div className="kv-val mono">{fmtP(t.technical.ema9 ?? null)}</div>
          </div>
          <div className="kv">
            <div className="kv-label">EMA-21</div>
            <div className="kv-val mono">{fmtP(t.technical.ema21 ?? null)}</div>
          </div>
          <div className="kv">
            <div className="kv-label">ثقة الإشارة</div>
            <div className="kv-val mono">{t.technical.confidence ?? '—'}%</div>
          </div>
          <div className="kv">
            <div className="kv-label">الارتباط</div>
            <div className="kv-val mono">{t.correlation != null ? t.correlation.toFixed(2) : '—'}</div>
          </div>
        </div>
      </div>

      {/* ── قسم 4: تقييم المشاعر ── */}
      <div className="drawer-sec">
        <div className="drawer-sec-title">📰 تقييم المشاعر (Sentiment Agent)</div>
        <div className="kv-grid">
          <div className="kv">
            <div className="kv-label">التوجه العام</div>
            <div className="kv-val">{t.sentiment.label}</div>
          </div>
          <div className="kv">
            <div className="kv-label">نقاط المشاعر</div>
            <div className="kv-val mono">{t.sentiment.score ?? '—'}</div>
          </div>
          <div className="kv">
            <div className="kv-label">عدد الأخبار</div>
            <div className="kv-val mono">{t.sentiment.news}</div>
          </div>
          <div className="kv">
            <div className="kv-label">متوسط المصداقية</div>
            <div className="kv-val mono">{t.sentiment.credibility ?? '—'}%</div>
          </div>
          <div className="kv">
            <div className="kv-label">ثقة التقييم</div>
            <div className="kv-val mono">{t.sentiment.confidence ?? '—'}%</div>
          </div>
        </div>
      </div>

      {/* ── قسم 5: الامتثال الشرعي ── */}
      <div className="drawer-sec">
        <div className="drawer-sec-title">☾ الامتثال الشرعي</div>
        <div className="kv-grid">
          <div className="kv">
            <div className="kv-label">الحالة الشرعية</div>
            <div className="kv-val">
              {t.shariah.status === 'halal'
                ? <span className="badge badge-mint">✓ حلال</span>
                : t.shariah.status === 'haram'
                ? <span className="badge badge-coral">⛔ حرام</span>
                : <span className="badge badge-amber">غير مصنَّف</span>}
            </div>
          </div>
          <div className="kv">
            <div className="kv-label">طريقة التصنيف</div>
            <div className="kv-val">{t.shariah.method}</div>
          </div>
          <div className="kv">
            <div className="kv-label">ثقة التصنيف</div>
            <div className="kv-val mono">{t.shariah.confidence ?? '—'}%</div>
          </div>
        </div>
      </div>

      {/* ── قسم 6: إدارة المخاطر ── */}
      <div className="drawer-sec">
        <div className="drawer-sec-title">🛡️ تقييم المخاطر (Risk Agent)</div>
        <div className="kv-grid">
          <div className="kv">
            <div className="kv-label">حجم المركز ($)</div>
            <div className="kv-val mono text-azure" style={{ fontWeight: 700 }}>{money(t.risk.size)}</div>
          </div>
          <div className="kv">
            <div className="kv-label">معامل Kelly</div>
            <div className="kv-val mono">{t.risk.kelly}</div>
          </div>
          <div className="kv">
            <div className="kv-label">مساهمة في الحرارة</div>
            <div className="kv-val mono">{t.risk.heat}%</div>
          </div>
          <div className="kv">
            <div className="kv-label">طريقة التحجيم</div>
            <div className="kv-val">{t.risk.method}</div>
          </div>
        </div>
      </div>

      {isOpen && (
        <div className="drawer-sec">
          <div className="drawer-sec-title">🧠 الخروج الذكي (Smart Exit)</div>
          <span className={`badge ${smartExitColorClass(t.smartExit.action)}`}>{smartExitActionLabelAr(t.smartExit.action)}</span>
          <div className="prog" style={{ marginTop: '8px' }}>
            <div
              className="prog-fill"
              style={{ width: `${Math.min(t.smartExit.score, 100)}%`, background: smartExitBarColorVar(t.smartExit.action) }}
            />
          </div>
          <div className="mono" style={{ fontSize: '11px', color: 'var(--muted)', marginTop: '4px' }}>
            {t.smartExit.score}/100
          </div>
        </div>
      )}

      <div className="drawer-sec">
        <div className="drawer-sec-title">💬 مبرر القرار</div>
        <div
          style={{
            background: 'rgba(255,255,255,0.04)',
            padding: '12px',
            borderRadius: 'var(--r-sm)',
            border: '1px solid var(--border)',
            fontSize: '12.5px',
            color: 'var(--text-dim)',
            lineHeight: '1.6',
          }}
        >
          {t.rationale}
        </div>
      </div>

      {isOpen && (
        <div className="btn-row" style={{ marginTop: '14px' }}>
          <button className="btn btn-primary" onClick={onEdit}>
            ✎ تعديل SL/TP
          </button>
          <button className="btn btn-danger" onClick={onCloseTrade}>
            إغلاق الصفقة يدوياً
          </button>
        </div>
      )}
    </>
  );
}

// ── Local helpers (avoid circular import with pages) ──
import { money, fmtPrice, pct, pnlClass as pnlClassFn } from '@/lib/dashboard/helpers';
function fmtP(n: number | null | undefined) {
  return fmtPrice(n);
}
function fmtPriceLive(n: number | null | undefined) {
  return fmtPrice(n);
}
function pctAr(n: number | null | undefined, dec = 1) {
  return pct(n, dec);
}
function pnlCls(n: number | null | undefined) {
  return pnlClassFn(n);
}
function closeReasonLabelAr(r: string | null | undefined) {
  if (!r) return '—';
  const map: Record<string, string> = {
    take_profit: 'هدف الربح 🎯',
    stop_loss: 'وقف الخسارة 🛑',
    manual: 'إغلاق يدوي ✋',
    manual_close: 'إغلاق يدوي ✋',
    smart_exit: 'خروج ذكي 🧠',
  };
  return map[r] || r;
}
function smartExitColorClass(a: string) {
  if (!a) return 'badge-mint';
  const u = a.toUpperCase();
  return u === 'EXIT NOW' || u === 'EXIT_NOW' ? 'badge-coral' : u === 'REDUCE' ? 'badge-amber' : 'badge-mint';
}
function smartExitBarColorVar(a: string) {
  if (!a) return 'var(--mint)';
  const u = a.toUpperCase();
  return u === 'EXIT NOW' || u === 'EXIT_NOW' ? 'var(--coral)' : u === 'REDUCE' ? 'var(--amber)' : 'var(--mint)';
}
function smartExitActionLabelAr(a: string) {
  if (!a || a === '—') return '—';
  const u = a.toUpperCase();
  if (u === 'EXIT_NOW' || u === 'EXIT NOW') return 'EXIT NOW';
  if (u === 'REDUCE') return 'REDUCE';
  if (u === 'HOLD') return 'HOLD';
  return a;
}
function timeAgoAr(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (isNaN(d.getTime())) return '—';
  const diffMs = Date.now() - d.getTime();
  const sec = Math.floor(diffMs / 1000);
  if (sec < 0) return 'الآن';
  if (sec < 60) return `منذ ${sec}ث`;
  const min = Math.floor(sec / 60);
  if (min < 60) return `منذ ${min}د`;
  const hr = Math.floor(min / 60);
  if (hr < 24) return `منذ ${hr}س`;
  const day = Math.floor(hr / 24);
  if (day === 1) {
    const hh = String(d.getHours()).padStart(2, '0');
    const mm = String(d.getMinutes()).padStart(2, '0');
    return `أمس ${hh}:${mm}`;
  }
  if (day < 30) return `قبل ${day} ${day <= 10 ? 'أيام' : 'يوماً'}`;
  return `قبل ${Math.floor(day / 30)} شهر`;
}
function trendLabel(adx: number | null | undefined): string {
  if (adx === null || adx === undefined) return '—';
  if (adx >= 25) return 'قوي';
  if (adx >= 15) return 'متوسط';
  return 'ضعيف';
}
function shariahMethodLabel(method: string | null | undefined): string {
  if (!method) return '—';
  const map: Record<string, string> = {
    static_list: 'قائمة ثابتة',
    financial_filter: 'فلتر مالي',
    ai_classified: 'ذكاء اصطناعي',
    data_unavailable: 'بيانات غير متوفرة',
    known_halal_bypass: 'قائمة حلال',
    manual: 'يدوي',
    default: 'افتراضي',
  };
  return map[method] || method;
}
function HeatRingSVG({ pctVal, cap, size = 96, stroke = 9 }: { pctVal: number; cap: number; size?: number; stroke?: number }) {
  const r = (size - stroke) / 2;
  const c = 2 * Math.PI * r;
  const ratio = Math.min(pctVal / 100, 1);
  const color = pctVal < cap * 0.6 ? '#2fd9a6' : pctVal < cap * 0.9 ? '#ffb84d' : '#ff6b6b';
  const offset = (ratio * c).toFixed(1);
  const total = c.toFixed(1);
  return (
    <div className="ring-wrap">
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`}>
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="rgba(140,145,165,0.28)" strokeWidth={stroke} />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          stroke={color}
          strokeWidth={stroke}
          strokeDasharray={`${offset} ${total}`}
          strokeLinecap="round"
          transform={`rotate(-90 ${size / 2} ${size / 2})`}
        />
      </svg>
      <div className="ring-val">
        <b>{pctVal}%</b>
        <span>حد {cap}%</span>
      </div>
    </div>
  );
}
