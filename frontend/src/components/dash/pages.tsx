'use client';

import React, { useEffect, useRef } from 'react';
import { BrokerStatusPanel } from '@/components/broker/BrokerStatusPanel';
import { BrokerOrdersTable } from '@/components/broker/BrokerOrdersTable';
import { useBrokerStatus } from '@/hooks/useBrokerStatus';
import {
  Chart,
  LineController,
  LineElement,
  PointElement,
  LinearScale,
  CategoryScale,
  Tooltip,
  Legend,
  Filler,
  DoughnutController,
  ArcElement,
} from 'chart.js';
import { money, fmtPrice, pct, pnlClass, closeReasonLabel } from '@/lib/dashboard/helpers';
import { RISK_CONSTANTS, PRINCIPLES, INITIAL_CAPITAL } from '@/lib/dashboard/constants';
import { computePeriodPerformance } from '@/lib/dashboard/adapter';
import type {
  AgentCardData,
  WatchlistRowData,
  TradeRowData,
  ReportFeedItemData,
  AlertFeedItemData,
  PortfolioData,
} from '@/lib/dashboard/types';
import {
  Ticker,
  KPI,
  AgentCard,
  PositionRow,
  ReportFeedItem,
  AlertFeedItem,
  TradeRow,
  WatchlistRow,
} from './widgets';

Chart.register(
  LineController,
  LineElement,
  PointElement,
  LinearScale,
  CategoryScale,
  Tooltip,
  Legend,
  Filler,
  DoughnutController,
  ArcElement,
);

/* eslint-disable react-hooks/exhaustive-deps */

function getThemeColors() {
  if (typeof document === 'undefined') return { grid: 'rgba(255,255,255,0.06)', tick: '#9096ab', bg: '#06070c' };
  const light = document.documentElement.getAttribute('data-theme') === 'light';
  return {
    grid: light ? 'rgba(20,24,38,0.08)' : 'rgba(255,255,255,0.06)',
    tick: light ? '#6b7180' : '#9096ab',
    bg: light ? '#eef1f7' : '#06070c',
  };
}

// ── Equity Chart (real data from closed trades) ────────────────
export function EquityChart({ equity, trades, id }: { equity: number; trades: TradeRowData[]; id: string }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const chartRef = useRef<any>(null);

  useEffect(() => {
    if (!canvasRef.current) return;
    if (chartRef.current) {
      chartRef.current.destroy();
      chartRef.current = null;
    }
    const c = getThemeColors();

    const closed = trades
      .filter((t) => t.status === 'closed' && (t.rawClosedAt || t.closedAt))
      .slice()
      .sort((a, b) => {
        const da = a.rawClosedAt || a.closedAt || '';
        const db = b.rawClosedAt || b.closedAt || '';
        return da.localeCompare(db);
      });

    let runningBalance = INITIAL_CAPITAL;
    const data: number[] = [INITIAL_CAPITAL];
    const labels: string[] = ['البداية'];
    for (const t of closed) {
      runningBalance += t.pnl ?? 0;
      data.push(Math.round(runningBalance));
      labels.push(t.closedAt || t.rawClosedAt || '');
    }
    data.push(Math.round(equity || INITIAL_CAPITAL));
    labels.push('اليوم');

    chartRef.current = new Chart(canvasRef.current, {
      type: 'line',
      data: {
        labels,
        datasets: [
          {
            label: 'حقوق المحفظة',
            data,
            borderColor: '#2fd9a6',
            backgroundColor: 'rgba(47,217,166,0.10)',
            tension: 0.35,
            pointRadius: data.length > 60 ? 0 : 2,
            borderWidth: 2.4,
            fill: true,
          },
          {
            label: 'رأس المال الأولي',
            data: data.map(() => INITIAL_CAPITAL),
            borderColor: 'rgba(140,145,165,0.55)',
            borderDash: [4, 4],
            pointRadius: 0,
            borderWidth: 1.3,
            fill: false,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { align: 'end', labels: { color: c.tick, font: { size: 11, family: 'IBM Plex Sans Arabic' } } },
          tooltip: { enabled: true },
        },
        scales: {
          x: { grid: { color: c.grid }, ticks: { color: c.tick, font: { size: 10 }, maxTicksLimit: 8 } },
          y: {
            grid: { color: c.grid },
            ticks: { color: c.tick, font: { size: 10 }, callback: (val: string | number) => '$' + Number(val).toLocaleString('en-US') },
          },
        },
      },
    });
    return () => {
      chartRef.current?.destroy();
      chartRef.current = null;
    };
  }, [equity, trades]);

  return (
    <div className="chart-wrap" style={{ height: '240px' }}>
      <canvas ref={canvasRef} id={id} />
    </div>
  );
}

// ── Score Doughnut Chart ────────────────────────────────────────
export function ScoreChart({ id }: { id: string }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const chartRef = useRef<any>(null);

  useEffect(() => {
    if (!canvasRef.current) return;
    if (chartRef.current) {
      chartRef.current.destroy();
      chartRef.current = null;
    }
    const c = getThemeColors();
    chartRef.current = new Chart(canvasRef.current, {
      type: 'doughnut',
      data: {
        labels: ['تحليل فني 60%', 'تحليل مشاعر 25%', 'نمط شموع 15%'],
        datasets: [
          {
            data: [60, 25, 15],
            backgroundColor: ['#5b8def', '#a78bfa', '#22d3ee'],
            borderWidth: 0,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        cutout: '68%',
        plugins: {
          legend: { position: 'bottom', labels: { color: c.tick, font: { size: 11, family: 'IBM Plex Sans Arabic' }, padding: 12 } },
        },
      },
    });
    return () => {
      chartRef.current?.destroy();
      chartRef.current = null;
    };
  }, []);

  return (
    <div className="chart-wrap" style={{ height: '240px' }}>
      <canvas ref={canvasRef} id={id} />
    </div>
  );
}

// ── OVERVIEW PAGE ───────────────────────────────────────────────
export function OverviewPage({
  portfolio,
  watchlist,
  trades,
  agents,
  reports,
  alerts,
  onOpenTrade,
}: {
  portfolio: PortfolioData;
  watchlist: WatchlistRowData[];
  trades: TradeRowData[];
  agents: AgentCardData[];
  reports: ReportFeedItemData[];
  alerts: AlertFeedItemData[];
  onOpenTrade: (id: string) => void;
}) {
  const openTrades = trades.filter((t) => t.status === 'open');
  const activityFeed = alerts.slice(0, 5);
  const recentReports = reports.slice(0, 4);

  const weeklyPerf = computePeriodPerformance(trades, 7, 'الأداء الأسبوعي (آخر 7 أيام)');
  const monthlyPerf = computePeriodPerformance(trades, 30, 'الأداء الشهري (آخر 30 يوماً)');

  return (
    <>
      <Ticker items={watchlist} />
      <div className="kpi-row" style={{ marginTop: '14px' }}>
        <KPI label="رصيد المحفظة" value={money(portfolio.equity)} sub={`▲ ${pct(portfolio.totalPnlPct, 2)} منذ البداية (${money(portfolio.initial)})`} tint="mint" valueClass="up" />
        <KPI
          label="ربح/خسارة اليوم"
          value={money(portfolio.dailyPnl)}
          sub={`حد قاطع الدائرة ${money(portfolio.dailyLossThreshold)}`}
          tint={portfolio.dailyPnl >= 0 ? 'mint' : 'coral'}
          valueClass={pnlClass(portfolio.dailyPnl)}
        />
        <KPI label="رأس المال المُوظَّف" value={money(portfolio.deployed)} sub={`حرارة المحفظة ${portfolio.heatPct}% من حد ${portfolio.heatCap}%`} tint="azure" />
        <KPI label="الصفقات المفتوحة" value={`${portfolio.openPositions}`} sub={`${portfolio.activeCooldowns} رمز في فترة تبريد`} tint="violet" />
      </div>

      {/* ملخص الأداء الأسبوعي والشهري */}
      <div className="grid2" style={{ marginTop: '14px' }}>
        <div className="card glass tint-azure">
          <div className="card-header">
            <div>
              <div className="card-title">📅 {weeklyPerf.periodLabel}</div>
              <div className="card-title-sub">الصفقات المفتوحة والنتائج الفعلية للسبعة أيام الماضية</div>
            </div>
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: '8px', textAlign: 'center' }}>
            <div style={{ padding: '8px', borderRadius: '6px', background: 'rgba(255,255,255,0.03)' }}>
              <div style={{ fontSize: '11px', color: 'var(--muted)' }}>صفقات تم فتحها</div>
              <div className="mono" style={{ fontSize: '18px', fontWeight: 700, color: 'var(--azure)' }}>{weeklyPerf.totalTradesOpened}</div>
            </div>
            <div style={{ padding: '8px', borderRadius: '6px', background: 'rgba(255,255,255,0.03)' }}>
              <div style={{ fontSize: '11px', color: 'var(--muted)' }}>رابحة / خاسرة</div>
              <div className="mono" style={{ fontSize: '15px', fontWeight: 600 }}>
                <span className="text-mint">{weeklyPerf.winningTrades}</span> / <span className="text-coral">{weeklyPerf.losingTrades}</span>
              </div>
            </div>
            <div style={{ padding: '8px', borderRadius: '6px', background: 'rgba(255,255,255,0.03)' }}>
              <div style={{ fontSize: '11px', color: 'var(--muted)' }}>نسبة النجاح</div>
              <div className="mono" style={{ fontSize: '18px', fontWeight: 700, color: weeklyPerf.winRatePct >= 50 ? 'var(--mint)' : 'var(--amber)' }}>
                {weeklyPerf.winRatePct.toFixed(0)}%
              </div>
            </div>
          </div>
          <div style={{ marginTop: '10px', display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '6px 10px', borderRadius: '6px', background: 'rgba(255,255,255,0.03)' }}>
            <span style={{ fontSize: '12px', color: 'var(--text-dim)' }}>مبلغ الربح / الخسارة:</span>
            <b className={`mono ${pnlClass(weeklyPerf.totalPnl)}`} style={{ fontSize: '16px' }}>{money(weeklyPerf.totalPnl)}</b>
          </div>
        </div>

        <div className="card glass tint-violet">
          <div className="card-header">
            <div>
              <div className="card-title">📆 {monthlyPerf.periodLabel}</div>
              <div className="card-title-sub">الصفقات المفتوحة والنتائج الفعلية للـ 30 يوماً الماضية</div>
            </div>
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: '8px', textAlign: 'center' }}>
            <div style={{ padding: '8px', borderRadius: '6px', background: 'rgba(255,255,255,0.03)' }}>
              <div style={{ fontSize: '11px', color: 'var(--muted)' }}>صفقات تم فتحها</div>
              <div className="mono" style={{ fontSize: '18px', fontWeight: 700, color: 'var(--violet)' }}>{monthlyPerf.totalTradesOpened}</div>
            </div>
            <div style={{ padding: '8px', borderRadius: '6px', background: 'rgba(255,255,255,0.03)' }}>
              <div style={{ fontSize: '11px', color: 'var(--muted)' }}>رابحة / خاسرة</div>
              <div className="mono" style={{ fontSize: '15px', fontWeight: 600 }}>
                <span className="text-mint">{monthlyPerf.winningTrades}</span> / <span className="text-coral">{monthlyPerf.losingTrades}</span>
              </div>
            </div>
            <div style={{ padding: '8px', borderRadius: '6px', background: 'rgba(255,255,255,0.03)' }}>
              <div style={{ fontSize: '11px', color: 'var(--muted)' }}>نسبة النجاح</div>
              <div className="mono" style={{ fontSize: '18px', fontWeight: 700, color: monthlyPerf.winRatePct >= 50 ? 'var(--mint)' : 'var(--amber)' }}>
                {monthlyPerf.winRatePct.toFixed(0)}%
              </div>
            </div>
          </div>
          <div style={{ marginTop: '10px', display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '6px 10px', borderRadius: '6px', background: 'rgba(255,255,255,0.03)' }}>
            <span style={{ fontSize: '12px', color: 'var(--text-dim)' }}>مبلغ الربح / الخسارة:</span>
            <b className={`mono ${pnlClass(monthlyPerf.totalPnl)}`} style={{ fontSize: '16px' }}>{money(monthlyPerf.totalPnl)}</b>
          </div>
        </div>
      </div>

      <div className="grid2" style={{ marginTop: '14px' }}>
        <div className="card glass">
          <div className="card-header">
            <div>
              <div className="card-title">نمو حقوق المحفظة — آخر 30 يوم</div>
              <div className="card-title-sub">مقابل رأس المال الأولي {money(portfolio.initial)}</div>
            </div>
          </div>
          <EquityChart id="chartEquityOverview" equity={portfolio.equity} trades={trades} />
        </div>
        <div className="card glass">
          <div className="card-header">
            <div className="card-title">أحدث النشاط</div>
            <button className="card-action" onClick={() => undefined}>عرض الكل ←</button>
          </div>
          <div>
            {activityFeed.length > 0 ? (
              activityFeed.map((al) => <AlertFeedItem key={al.id} al={al} />)
            ) : (
              <div className="empty-note">لا أحداث</div>
            )}
          </div>
        </div>
      </div>

      <div className="grid2" style={{ marginTop: '14px' }}>
        <div className="card glass">
          <div className="card-header">
            <div className="card-title">الصفقات المفتوحة</div>
            <button className="card-action" onClick={() => undefined}>التفاصيل ←</button>
          </div>
          <div>
            {openTrades.length > 0 ? (
              openTrades.map((t) => <PositionRow key={t.id} t={t} onClick={() => onOpenTrade(t.id)} />)
            ) : (
              <div className="empty-note">لا صفقات مفتوحة حالياً</div>
            )}
          </div>
        </div>
        <div className="card glass">
          <div className="card-header">
            <div className="card-title">حالة الوكلاء السريعة</div>
            <button className="card-action" onClick={() => undefined}>التفاصيل ←</button>
          </div>
          <div className="agent-grid" style={{ gridTemplateColumns: '1fr 1fr' }}>
            {agents.slice(0, 4).map((a) => (
              <AgentCard key={a.name} a={a} compact />
            ))}
          </div>
        </div>
      </div>

      <div className="card glass" style={{ marginTop: '14px' }}>
        <div className="card-header">
          <div className="card-title">أحدث التقارير الفنية والمشاعر</div>
          <button className="card-action" onClick={() => undefined}>عرض الكل ←</button>
        </div>
        <div>
          {recentReports.length > 0 ? (
            recentReports.map((r, i) => <ReportFeedItem key={i} r={r} />)
          ) : (
            <div className="empty-note">لا تقارير</div>
          )}
        </div>
      </div>
    </>
  );
}

// ── TRADES PAGE ─────────────────────────────────────────────────
export function TradesPage({
  portfolio,
  trades,
  filter,
  setFilter,
  search,
  setSearch,
  onOpenTrade,
  onEdit,
  onClose,
}: {
  portfolio: PortfolioData;
  trades: TradeRowData[];
  filter: string;
  setFilter: (f: string) => void;
  search: string;
  setSearch: (s: string) => void;
  onOpenTrade: (id: string) => void;
  onEdit: (id: string) => void;
  onClose: (id: string) => void;
}) {
  const [sortBy, setSortBy] = React.useState<string>('default');

  const open = trades.filter((t) => t.status === 'open');
  const closed = trades.filter((t) => t.status === 'closed');
  const deployed = open.reduce((s, t) => s + (t.risk.size || 0), 0);
  const avgScore = trades.length ? trades.reduce((s, t) => s + t.score, 0) / trades.length : 0;
  const avgRR = trades.length ? trades.reduce((s, t) => s + (t.rr || 0), 0) / trades.filter((t) => t.rr != null).length || 0 : 0;

  const filtered = (() => {
    let list = trades.filter((t) => {
      if (filter === 'open' && t.status !== 'open') return false;
      if (filter === 'closed' && t.status !== 'closed') return false;
      if (search) {
        const q = search.toUpperCase();
        if (!t.symbol.toUpperCase().includes(q) && !t.id.toUpperCase().includes(q)) return false;
      }
      return true;
    });

    if (sortBy === 'default') {
      // الصفقات المفتوحة أولاً ثم المغلقة بتاريخ الإغلاق الأحدث
      list = list.slice().sort((a, b) => {
        if (a.status === 'open' && b.status !== 'open') return -1;
        if (a.status !== 'open' && b.status === 'open') return 1;
        if (a.status === 'closed' && b.status === 'closed') {
          const da = a.closedAt || '';
          const db = b.closedAt || '';
          return db.localeCompare(da); // الأحدث أولاً
        }
        return 0;
      });
    } else if (sortBy === 'closed_desc') {
      // المغلقة حديثاً
      list = list.slice().sort((a, b) => {
        if (a.status !== 'closed' && b.status === 'closed') return 1;
        if (a.status === 'closed' && b.status !== 'closed') return -1;
        if (a.status !== 'closed' && b.status !== 'closed') return 0;
        const da = a.closedAt || '';
        const db = b.closedAt || '';
        return db.localeCompare(da);
      });
    } else if (sortBy === 'closed_asc') {
      // المغلقة قديماً
      list = list.slice().sort((a, b) => {
        if (a.status !== 'closed' && b.status === 'closed') return 1;
        if (a.status === 'closed' && b.status !== 'closed') return -1;
        if (a.status !== 'closed' && b.status !== 'closed') return 0;
        const da = a.closedAt || '';
        const db = b.closedAt || '';
        return da.localeCompare(db);
      });
    } else if (sortBy === 'capital_desc') {
      // الأعلى في رأس المال
      list = list.slice().sort((a, b) => {
        const sa = a.risk?.size || 0;
        const sb = b.risk?.size || 0;
        return sb - sa;
      });
    } else if (sortBy === 'capital_asc') {
      // الأقل في رأس المال
      list = list.slice().sort((a, b) => {
        const sa = a.risk?.size || 0;
        const sb = b.risk?.size || 0;
        return sa - sb;
      });
    } else if (sortBy === 'opened_desc') {
      // الأحدث فتحاً
      list = list.slice().sort((a, b) => {
        const da = a.rawOpenedAt || a.opened || '';
        const db = b.rawOpenedAt || b.opened || '';
        return db.localeCompare(da);
      });
    } else if (sortBy === 'opened_asc') {
      // الأقدم فتحاً
      list = list.slice().sort((a, b) => {
        const da = a.rawOpenedAt || a.opened || '';
        const db = b.rawOpenedAt || b.opened || '';
        return da.localeCompare(db);
      });
    } else if (sortBy === 'pnl_desc') {
      // الأعلى ربحاً
      list = list.slice().sort((a, b) => {
        const pa = a.pnl || 0;
        const pb = b.pnl || 0;
        return pb - pa;
      });
    } else if (sortBy === 'pnl_asc') {
      // الأعلى خسارة
      list = list.slice().sort((a, b) => {
        const pa = a.pnl || 0;
        const pb = b.pnl || 0;
        return pa - pb;
      });
    }

    return list;
  })();

  return (
    <>
      <div className="kpi-row">
        <KPI label="صفقات مفتوحة" value={`${open.length} / ${portfolio.maxPositions}`} sub={`من إجمالي ${trades.length} صفقة مسجَّلة`} tint="azure" />
        <KPI label="رأس المال المُوظَّف" value={money(deployed)} sub="Kelly-adjusted sizing" tint="violet" />
        <KPI label="متوسط نتيجة القرار" value={avgScore.toFixed(1)} sub="الحد الأدنى للتنفيذ 62" tint="mint" />
        <KPI label="متوسط R:R للمفتوحة" value={avgRR.toFixed(2)} sub="الحد الأدنى 1.5" tint="amber" />
      </div>

      <div className="card glass" style={{ marginTop: '14px' }}>
        <div className="card-header" style={{ flexWrap: 'wrap', gap: '10px' }}>
          <div className="tabs">
            <button className={`tab ${filter === 'all' ? 'active' : ''}`} onClick={() => setFilter('all')}>
              الكل ({trades.length})
            </button>
            <button className={`tab ${filter === 'open' ? 'active' : ''}`} onClick={() => setFilter('open')}>
              مفتوحة ({open.length})
            </button>
            <button className={`tab ${filter === 'closed' ? 'active' : ''}`} onClick={() => setFilter('closed')}>
              مغلقة ({closed.length})
            </button>
          </div>
          <div style={{ display: 'flex', gap: '10px', alignItems: 'center' }}>
            <select
              className="select"
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value)}
              style={{ width: '180px', height: '36px', padding: '0 8px', borderRadius: '6px', fontSize: '13px' }}
            >
              <option value="default">الترتيب التلقائي</option>
              <option value="closed_desc">📅 المغلقة حديثاً</option>
              <option value="closed_asc">📅 المغلقة قديماً</option>
              <option value="opened_desc">🕒 الأحدث فتحاً</option>
              <option value="opened_asc">🕒 الأقدم فتحاً</option>
              <option value="capital_desc">💰 الأعلى في رأس المال</option>
              <option value="capital_asc">💰 الأقل في رأس المال</option>
              <option value="pnl_desc">📈 الأعلى ربحاً</option>
              <option value="pnl_asc">📉 الأعلى خسارة</option>
            </select>
            <div className="search-box" style={{ width: '220px' }}>
              <input className="input" placeholder="ابحث برمز أو معرف…" value={search} onChange={(e) => setSearch(e.target.value)} />
              <svg fill="none" viewBox="0 0 24 24" stroke="currentColor"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M21 21l-4.35-4.35M17 10.5a6.5 6.5 0 11-13 0 6.5 6.5 0 0113 0z"/></svg>
            </div>
          </div>
        </div>
        <div className="tbl-wrap">
          <table className="tbl">
            <thead>
            <tr>
                <th>الرمز</th>
                <th>الاتجاه</th>
                <th>الحالة</th>
                <th>الدخول</th>
                <th>الحالي/الخروج</th>
                <th>المبلغ الموظَّف</th>
                <th>الربح/الخسارة</th>
                <th>النتيجة</th>
                <th>R:R</th>
                <th>التاريخ</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {filtered.length > 0 ? (
                filtered.map((t) => (
                  <TradeRow
                    key={t.id}
                    t={t}
                    onOpen={() => onOpenTrade(t.id)}
                    onEdit={() => onEdit(t.id)}
                    onClose={() => onClose(t.id)}
                  />
                ))
              ) : (
                <tr>
                  <td colSpan={11} className="empty-note">
                    لا صفقات مطابقة
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}

// ── WATCHLIST PAGE ──────────────────────────────────────────────
export function WatchlistPage({
  watchlist,
  search,
  setSearch,
  onAdd,
  onRemove,
}: {
  watchlist: WatchlistRowData[];
  search: string;
  setSearch: (s: string) => void;
  onAdd: () => void;
  onRemove: (symbol: string) => void;
}) {
  const filtered = search
    ? watchlist.filter((w) => w.symbol.toUpperCase().includes(search.toUpperCase()) || w.name.toUpperCase().includes(search.toUpperCase()))
    : watchlist;
  const halal = watchlist.filter((w) => w.shariah === 'halal').length;
  const haram = watchlist.filter((w) => w.shariah === 'haram').length;
  const cooling = watchlist.filter((w) => w.cooldown > 0).length;

  return (
    <>
      <div className="kpi-row">
        <KPI label="إجمالي الأصول" value={`${watchlist.length}`} tint="azure" />
        <KPI label="حلال" value={`${halal}`} tint="mint" valueClass="text-mint" />
        <KPI label="حرام" value={`${haram}`} tint="coral" valueClass="text-coral" />
        <KPI label="تبريد نشط" value={`${cooling}`} tint="amber" valueClass="text-amber" />
      </div>

      <div className="card" style={{ marginTop: '14px' }}>
        <div className="card-header">
          <div>
            <div className="card-title">قائمة المراقبة والامتثال الشرعي</div>
            <div className="card-title-sub">الأصل غير المصنَّف = محجوب افتراضياً (Fail-Safe)</div>
          </div>
          <button className="btn btn-primary" onClick={onAdd}>
            + إضافة أصل
          </button>
        </div>
        <input
          className="input search-box"
          style={{ width: '200px', marginBottom: '12px' }}
          placeholder="بحث..."
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <div className="tbl-wrap">
          <table className="tbl">
            <thead>
              <tr>
                <th>الأصل</th>
                <th>النوع</th>
                <th>السعر</th>
                <th>24س</th>
                <th>الحالة الشرعية</th>
                <th>طريقة التصنيف</th>
                <th>الثقة</th>
                <th>آخر مسح</th>
                <th>التبريد</th>
                <th>إزالة</th>
              </tr>
            </thead>
            <tbody>
              {filtered.length > 0 ? (
                filtered.map((w) => <WatchlistRow key={w.symbol} w={w} onRemove={() => onRemove(w.symbol)} />)
              ) : (
                <tr>
                  <td colSpan={10} className="empty-note">
                    لا أصول مطابقة
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      <div className="card glass tint-amber" style={{ marginTop: '14px', display: 'flex', gap: '12px', alignItems: 'flex-start' }}>
        <div style={{ fontSize: '28px' }}>☾</div>
        <div style={{ fontSize: '12.5px', color: 'var(--text-dim)', lineHeight: '1.7' }}>
          مبدأ الفشل الآمن الشرعي: أي أصل جديد يبدأ بحالة غير مصنَّف ويُحجب تلقائياً حتى يُفحص عبر
          القوائم الثابتة (كحول، قمار، تبغ، بنوك تقليدية، ترفيه للبالغين، لحم خنزير، أسلحة) ثم الفلاتر
          المالية (نسبة الدين &lt; 33%، دخل الفوائد &lt; 5%) وأخيراً تصنيف الذكاء الاصطناعي عند الحاجة.
          لوكيل الشريعة حق نقض دائم على أي قرار تداول.
        </div>
      </div>
    </>
  );
}

// ── PERFORMANCE PAGE ────────────────────────────────────────────
export function PerformancePage({
  portfolio,
  trades,
  onOpenTrade,
}: {
  portfolio: PortfolioData;
  trades: TradeRowData[];
  onOpenTrade: (id: string) => void;
}) {
  const closedT = trades.filter((t) => t.status === 'closed');
  const wins = closedT.filter((t) => (t.pnl ?? 0) > 0);
  const losses = closedT.filter((t) => (t.pnl ?? 0) <= 0);
  const winRate = closedT.length ? (wins.length / closedT.length) * 100 : 0;
  const avgRR = closedT.length ? closedT.reduce((s, t) => s + (t.rr || 0), 0) / (closedT.filter((t) => t.rr != null).length || 1) : 0;
  const best = closedT.length ? closedT.reduce((a, b) => ((b.pnlPct ?? 0) > (a.pnlPct ?? 0) ? b : a)) : null;
  const worst = closedT.length ? closedT.reduce((a, b) => ((b.pnlPct ?? 0) < (a.pnlPct ?? 0) ? b : a)) : null;

  const reasonMap: Record<string, { count: number; color: string }> = {
    full_tp: { count: 0, color: 'mint' },
    tp3_full_exit: { count: 0, color: 'mint' },
    take_profit: { count: 0, color: 'mint' },
    stop_loss: { count: 0, color: 'coral' },
    trailing: { count: 0, color: 'coral' },
    trailing_stop: { count: 0, color: 'coral' },
    breakeven: { count: 0, color: 'amber' },
    manual: { count: 0, color: 'azure' },
    manual_close: { count: 0, color: 'azure' },
    smart_exit: { count: 0, color: 'violet' },
    broker_submit_failed: { count: 0, color: 'coral' },
  };
  closedT.forEach((t) => {
    const r = t.closeReason || 'manual_close';
    if (reasonMap[r]) {
      reasonMap[r].count++;
    } else {
      // Unknown reason — add it dynamically so it still appears in the chart
      reasonMap[r] = { count: 1, color: 'azure' };
    }
  });

  const weeklyPerf = computePeriodPerformance(trades, 7, 'الأداء الأسبوعي (آخر 7 أيام)');
  const monthlyPerf = computePeriodPerformance(trades, 30, 'الأداء الشهري (آخر 30 يوماً)');

  return (
    <>
      <div className="kpi-row">
        <KPI label="العائد الإجمالي" value={pct(portfolio.totalPnlPct, 2)} sub={`${money(portfolio.totalPnl)} من ${money(portfolio.initial)}`} tint="mint" valueClass="up" />
        <KPI label="معدل النجاح" value={`${winRate.toFixed(0)}%`} sub={`${wins.length} رابحة / ${losses.length} خاسرة من ${closedT.length}`} tint="azure" />
        <KPI label="متوسط R:R" value={avgRR.toFixed(2)} sub="الحد الأدنى المطلوب 1.5" tint="violet" />
        <KPI
          label="أفضل / أسوأ صفقة"
          value={best ? `${pct(best.pnlPct, 1)}` : '—'}
          sub={worst ? `${pct(worst.pnlPct, 1)} أسوأ` : ''}
          tint="amber"
          valueClass={pnlClass(best?.pnlPct ?? 0)}
        />
      </div>

      {/* قسم تفصيلي للأداء الأسبوعي والشهري */}
      <div className="grid2" style={{ marginTop: '14px' }}>
        <div className="card glass tint-azure">
          <div className="card-header">
            <div>
              <div className="card-title">📅 {weeklyPerf.periodLabel}</div>
              <div className="card-title-sub">تحليل الأداء للأسبوع الحالي (7 أيام)</div>
            </div>
          </div>
          <div className="kpi-row" style={{ gridTemplateColumns: 'repeat(2, 1fr)', gap: '10px' }}>
            <KPI label="صفقات تم فتحها" value={`${weeklyPerf.totalTradesOpened}`} sub="صفقة جديدة بالأسبوع" tint="azure" />
            <KPI label="نسبة النجاح" value={`${weeklyPerf.winRatePct.toFixed(0)}%`} sub={`${weeklyPerf.winningTrades} رابحة / ${weeklyPerf.losingTrades} خاسرة`} tint={weeklyPerf.winRatePct >= 50 ? 'mint' : 'amber'} />
          </div>
          <div style={{ marginTop: '14px', padding: '12px 14px', borderRadius: '8px', background: 'rgba(255,255,255,0.03)', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <div>
              <div style={{ fontSize: '12px', color: 'var(--text-dim)' }}>صافي مبلغ الربح / الخسارة الأسبوعي</div>
              <div style={{ fontSize: '10.5px', color: 'var(--muted)' }}>الربح/الخسارة المحققة في آخر 7 أيام</div>
            </div>
            <b className={`mono ${pnlClass(weeklyPerf.totalPnl)}`} style={{ fontSize: '20px' }}>
              {money(weeklyPerf.totalPnl)}
            </b>
          </div>
        </div>

        <div className="card glass tint-violet">
          <div className="card-header">
            <div>
              <div className="card-title">📆 {monthlyPerf.periodLabel}</div>
              <div className="card-title-sub">تحليل الأداء للشهر الحالي (30 يوماً)</div>
            </div>
          </div>
          <div className="kpi-row" style={{ gridTemplateColumns: 'repeat(2, 1fr)', gap: '10px' }}>
            <KPI label="صفقات تم فتحها" value={`${monthlyPerf.totalTradesOpened}`} sub="صفقة جديدة بالشهر" tint="violet" />
            <KPI label="نسبة النجاح" value={`${monthlyPerf.winRatePct.toFixed(0)}%`} sub={`${monthlyPerf.winningTrades} رابحة / ${monthlyPerf.losingTrades} خاسرة`} tint={monthlyPerf.winRatePct >= 50 ? 'mint' : 'amber'} />
          </div>
          <div style={{ marginTop: '14px', padding: '12px 14px', borderRadius: '8px', background: 'rgba(255,255,255,0.03)', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <div>
              <div style={{ fontSize: '12px', color: 'var(--text-dim)' }}>صافي مبلغ الربح / الخسارة الشهري</div>
              <div style={{ fontSize: '10.5px', color: 'var(--muted)' }}>الربح/الخسارة المحققة في آخر 30 يوماً</div>
            </div>
            <b className={`mono ${pnlClass(monthlyPerf.totalPnl)}`} style={{ fontSize: '20px' }}>
              {money(monthlyPerf.totalPnl)}
            </b>
          </div>
        </div>
      </div>

      <div className="grid2" style={{ marginTop: '14px' }}>
        <div className="card glass">
          <div className="card-header">
            <div className="card-title">منحنى حقوق المحفظة</div>
          </div>
          <EquityChart id="chartEquityPerf" equity={portfolio.equity} trades={trades} />
        </div>
        <div className="card glass">
          <div className="card-header">
            <div className="card-title">أسباب إغلاق الصفقات</div>
            <div className="card-title-sub">من {closedT.length} صفقة مغلقة</div>
          </div>
          <div>
            {Object.entries(reasonMap).map(([reason, info]) => {
              const total = closedT.length || 1;
              const pctVal = (info.count / total) * 100;
              return (
                <div key={reason} style={{ marginBottom: '10px' }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '12.5px', marginBottom: '4px' }}>
                    <span>{closeReasonLabel(reason)}</span>
                    <span className="mono">
                      {info.count} ({pctVal.toFixed(0)}%)
                    </span>
                  </div>
                  <div className="prog">
                    <div className="prog-fill" style={{ width: `${pctVal}%`, background: `var(--${info.color})` }} />
                  </div>
                </div>
              );
            })}
            {closedT.length === 0 && <div className="empty-note">لا صفقات مغلقة</div>}
          </div>
        </div>
      </div>

      <div className="card glass" style={{ marginTop: '14px' }}>
        <div className="card-header">
          <div className="card-title">سجل الصفقات المغلقة</div>
          <button className="card-action" onClick={() => undefined}>عرض في الصفقات ←</button>
        </div>
        <div className="tbl-wrap">
          <table className="tbl">
            <thead>
              <tr>
                <th>الرمز</th>
                <th>سبب الإغلاق</th>
                <th>الدخول</th>
                <th>الخروج</th>
                <th>الربح/الخسارة</th>
                <th>R:R</th>
                <th>أُغلقت</th>
              </tr>
            </thead>
            <tbody>
              {closedT.length > 0 ? (
                closedT.map((t) => (
                  <tr key={t.id} className="clickable" onClick={() => onOpenTrade(t.id)}>
                    <td className="mono" style={{ fontWeight: 600 }}>
                      {t.symbol}
                    </td>
                    <td>
                      <span className="badge badge-gray">{closeReasonLabel(t.closeReason)}</span>
                    </td>
                    <td className="mono">{fmtPrice(t.entry)}</td>
                    <td className="mono">{fmtPrice(t.current)}</td>
                    <td className="mono">
                      <span className={pnlClass(t.pnl)} style={{ fontWeight: 600 }}>
                        {money(t.pnl)}
                      </span>
                      <div style={{ fontSize: '10.5px' }} className={pnlClass(t.pnl)}>
                        {pct(t.pnlPct, 1)}
                      </div>
                    </td>
                    <td className="mono">{t.rr != null ? t.rr.toFixed(2) : '—'}</td>
                    <td style={{ fontSize: '11px', color: 'var(--muted)' }}>{t.closedAt || '—'}</td>
                  </tr>
                ))
              ) : (
                <tr>
                  <td colSpan={7} className="empty-note">
                    لا صفقات مغلقة
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}

// ── REPORTS PAGE ────────────────────────────────────────────────
export function ReportsPage({
  reports,
  filter,
  setFilter,
}: {
  reports: ReportFeedItemData[];
  filter: string;
  setFilter: (f: string) => void;
}) {
  const filtered = filter === 'all' ? reports : reports.filter((r) => r.kind === filter);

  return (
    <>
      <div className="grid2">
        <div className="card glass">
          <div className="card-header">
            <div>
              <div className="card-title">معادلة نقاط القرار</div>
              <div className="card-title-sub">النتيجة النهائية يجب أن تتجاوز 62 لتنفيذ الصفقة</div>
            </div>
          </div>
          <ScoreChart id="chartScoreWeights" />
        </div>
        <div className="card glass">
          <div className="card-header">
            <div className="card-title">الثوابت الحالية (risk_constants.py)</div>
          </div>
          <div className="kv-grid">
            {RISK_CONSTANTS.map((c) => (
              <div key={c.k} className="kv">
                <div className="kv-label mono">{c.k}</div>
                <div className="kv-val">{c.v}</div>
              </div>
            ))}
          </div>
        </div>
      </div>

      <div className="card glass" style={{ marginTop: '14px' }}>
        <div className="card-header" style={{ flexWrap: 'wrap', gap: '10px' }}>
          <div>
            <div className="card-title">بث التقارير — فني · مشاعر · شريعة</div>
            <div className="card-title-sub">مباشر من الوكلاء الثلاثة قبل بوابة القرار</div>
          </div>
          <div className="tabs">
            <button className={`tab ${filter === 'all' ? 'active' : ''}`} onClick={() => setFilter('all')}>
              الكل
            </button>
            <button className={`tab ${filter === 'technical' ? 'active' : ''}`} onClick={() => setFilter('technical')}>
              فني
            </button>
            <button className={`tab ${filter === 'sentiment' ? 'active' : ''}`} onClick={() => setFilter('sentiment')}>
              مشاعر
            </button>
            <button className={`tab ${filter === 'shariah' ? 'active' : ''}`} onClick={() => setFilter('shariah')}>
              شريعة
            </button>
          </div>
        </div>
        <div>
          {filtered.length > 0 ? (
            filtered.map((r, i) => <ReportFeedItem key={i} r={r} />)
          ) : (
            <div className="empty-note">لا تقارير مطابقة</div>
          )}
        </div>
      </div>
    </>
  );
}

// ── SYSTEM PAGE ─────────────────────────────────────────────────
export function SystemPage({
  agents,
  gemmaCalls,
  gemmaLimit,
  tradesToday,
  allHealthy,
  nextScanSeconds,
  lastScanTime,
}: {
  agents: AgentCardData[];
  gemmaCalls: number;
  gemmaLimit: number;
  tradesToday: number;
  allHealthy: boolean;
  nextScanSeconds: number;
  lastScanTime: string | null;
}) {
  const running = agents.filter((a) => a.status === 'running').length;
  const allRunning = running === agents.length;
  const gemmaPct = gemmaLimit > 0 ? Math.min((gemmaCalls / gemmaLimit) * 100, 100) : 0;

  return (
    <>
      <div className="kpi-row">
        <KPI label="الوكلاء العاملة" value={`${running}/${agents.length}`} sub={allRunning ? 'جميع الوكلاء تعمل' : 'بعض الوكلاء متوقف'} tint={allRunning ? 'mint' : 'amber'} />
        <KPI label="صحة النظام" value={allHealthy ? 'سليم' : 'تحذير'} sub={allHealthy ? 'لا قاطع دائرة' : 'راجع التنبيهات'} tint={allHealthy ? 'mint' : 'amber'} valueClass={allHealthy ? 'text-mint' : 'text-amber'} />
        <KPI label="صفقات اليوم" value={`${tradesToday}`} sub="من بداية اليوم UTC" tint="violet" />
        <KPI label="استهلاك Gemini اليومي" value={`${gemmaCalls}`} sub={`من ${gemmaLimit.toLocaleString('en-US')} طلب (${gemmaPct.toFixed(0)}%)`} tint="amber" />
      </div>

      <div className="card glass" style={{ marginTop: '14px' }}>
        <div className="card-header">
          <div>
            <div className="card-title">الوكلاء الستة — MATS Microservices</div>
            <div className="card-title-sub">FastAPI مستقلة، تواصل REST فقط عبر Orchestrator</div>
          </div>
        </div>
        <div className="agent-grid">
          {agents.map((a) => (
            <AgentCard key={a.name} a={a} />
          ))}
        </div>
      </div>

      <div className="grid2" style={{ marginTop: '14px' }}>
        <div className="card glass">
          <div className="card-header">
            <div>
              <div className="card-title">حصة Gemini API</div>
              <div className="card-title-sub">إعادة ضبط يومية عند منتصف الليل UTC</div>
            </div>
          </div>
          <div>
            <div style={{ marginBottom: '12px' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '12.5px', marginBottom: '4px' }}>
                <span>إجمالي الاستهلاك اليومي</span>
                <span className="mono">
                  {gemmaCalls.toLocaleString('en-US')}/{gemmaLimit.toLocaleString('en-US')}
                </span>
              </div>
              <div className="prog">
                <div className="prog-fill" style={{ width: `${gemmaPct}%`, background: gemmaPct < 70 ? 'var(--mint)' : gemmaPct < 90 ? 'var(--amber)' : 'var(--coral)' }} />
              </div>
            </div>
            <div style={{ fontSize: '11px', color: 'var(--muted)', marginTop: '8px' }}>
              {gemmaPct < 70 ? 'استهلاك ضمن الحدود الآمنة' : gemmaPct < 90 ? 'اقتراب من الحد — قد يلزم تدوير المفاتيح' : 'استهلاك مرتفع — راجع كاش Supabase'}
            </div>
          </div>
        </div>
        <div className="card glass">
          <div className="card-header">
            <div className="card-title">مكوّنات النظام</div>
          </div>
          <div className="tbl-wrap">
            <table className="tbl">
              <tbody>
                <tr>
                  <td>حالة الوكلاء</td>
                  <td className={allRunning ? 'text-mint' : 'text-amber'}>{running}/{agents.length} تعمل</td>
                </tr>
                <tr>
                  <td>قاطع الدائرة</td>
                  <td className={allHealthy ? 'text-mint' : 'text-coral'}>{allHealthy ? 'آمن' : 'مُفعَّل ⛔'}</td>
                </tr>
                <tr>
                  <td>الماسح الضوئي</td>
                  <td className="text-azure">{nextScanSeconds > 0 ? `المسح القادم خلال ${Math.ceil(nextScanSeconds / 60)}د` : 'في انتظار الجدولة'}</td>
                </tr>
                <tr>
                  <td>آخر مسح</td>
                  <td className="text-azure">{lastScanTime || '—'}</td>
                </tr>
                <tr>
                  <td>Position Monitor</td>
                  <td className="text-azure">نشط 60s</td>
                </tr>
                <tr>
                  <td>Scanner</td>
                  <td className="text-azure">نشط 5min</td>
                </tr>
                <tr>
                  <td>Position Monitor</td>
                  <td className="text-azure">نشط 60s</td>
                </tr>
                <tr>
                  <td>Docker Containers</td>
                  <td className="text-mint">7/7 سليمة</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>

      <div className="card" style={{ marginTop: '14px' }}>
        <div className="card-header">
          <div className="card-title">مبادئ النظام (MATS Constitution)</div>
        </div>
        <div className="grid3">
          {PRINCIPLES.map((p, i) => (
            <div key={i} className="kv" style={{ padding: '12px' }}>
              <div style={{ fontSize: '11px', fontWeight: 700, color: 'var(--azure)', marginBottom: '6px' }}>Principle {i + 1}</div>
              <div style={{ fontSize: '11.5px', color: 'var(--text-dim)', lineHeight: '1.6' }}>{p}</div>
            </div>
          ))}
        </div>
      </div>
    </>
  );
}

// ── ALERTS PAGE ─────────────────────────────────────────────────
export function AlertsPage({
  alerts,
  filter,
  setFilter,
  onMarkAllRead,
  onToggleRead,
}: {
  alerts: AlertFeedItemData[];
  filter: string;
  setFilter: (f: string) => void;
  onMarkAllRead: () => void;
  onToggleRead: (id: string) => void;
}) {
  const filtered = filter === 'all' ? alerts : alerts.filter((a) => a.sev === filter);
  const unread = alerts.filter((a) => !a.read).length;
  const critical = alerts.filter((a) => a.sev === 'critical' && !a.read).length;
  const warnings = alerts.filter((a) => a.sev === 'warning' && !a.read).length;
  const telegram = alerts.filter((a) => a.telegram).length;

  return (
    <>
      <div className="kpi-row">
        <KPI label="غير مقروء" value={`${unread}`} tint="azure" />
        <KPI label="حرجة" value={`${critical}`} tint="coral" valueClass="text-coral" />
        <KPI label="تحذيرات" value={`${warnings}`} tint="amber" valueClass="text-amber" />
        <KPI label="Telegram" value={`${telegram}`} tint="mint" valueClass="text-mint" />
      </div>

      <div className="card" style={{ marginTop: '14px' }}>
        <div className="card-header">
          <div className="card-title">سجل التنبيهات</div>
          <button className="btn btn-ghost btn-sm" onClick={onMarkAllRead}>
            تحديد الكل كمقروء
          </button>
        </div>
        <div className="tabs" style={{ marginBottom: '12px' }}>
          <button className={`tab ${filter === 'all' ? 'active' : ''}`} onClick={() => setFilter('all')}>
            الكل
          </button>
          <button className={`tab ${filter === 'critical' ? 'active' : ''}`} onClick={() => setFilter('critical')}>
            حرجة
          </button>
          <button className={`tab ${filter === 'error' ? 'active' : ''}`} onClick={() => setFilter('error')}>
            أخطاء
          </button>
          <button className={`tab ${filter === 'warning' ? 'active' : ''}`} onClick={() => setFilter('warning')}>
            تحذيرات
          </button>
          <button className={`tab ${filter === 'info' ? 'active' : ''}`} onClick={() => setFilter('info')}>
            معلومات
          </button>
        </div>
        <div>
          {filtered.length > 0 ? (
            filtered.map((al) => <AlertFeedItem key={al.id} al={al} onToggleRead={() => onToggleRead(al.id)} />)
          ) : (
            <div className="empty-note">لا تنبيهات</div>
          )}
        </div>
      </div>
    </>
  );
}

// ── Broker Execution Page ──────────────────────────────────────
export function BrokerDashPage() {
  const { health, positions, isLoading, error, lastUpdated, refetch } = useBrokerStatus(15000);

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <div>
          <h2 style={{ fontSize: '1.25rem', fontWeight: 'bold', margin: 0 }}>وكيل التنفيذ والوسيط (IBKR Execution)</h2>
          <p style={{ fontSize: '0.85rem', color: '#9096ab', margin: '4px 0 0 0' }}>
            مراقبة الاتصال ببوابة IBKR والتنفيذ الحي وإدارة قاطع الأمان للمحفظة
          </p>
        </div>
        <button
          onClick={refetch}
          className="btn btn-ghost btn-sm"
          style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}
        >
          🔄 تحديث الآن
        </button>
      </div>

      <BrokerStatusPanel
        health={health}
        isLoading={isLoading}
        error={error}
        lastUpdated={lastUpdated}
      />

      <BrokerOrdersTable positions={positions} isLoading={isLoading} />
    </div>
  );
}
