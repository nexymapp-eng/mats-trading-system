'use client';

import React from 'react';
import {
  money,
  fmtPrice,
  pct,
  pnlClass,
  symbolInitials,
  shariahBadge,
  directionBadge,
  statusBadge,
  closeReasonLabel,
  agentStatusDot,
  agentStatusLabel,
  kindLabel,
  sentimentLabel,
  alertIcon,
  severityColor,
  categoryLabel,
  heatRingSVG,
} from '@/lib/dashboard/helpers';
import type {
  AgentCardData,
  WatchlistRowData,
  TradeRowData,
  ReportFeedItemData,
  AlertFeedItemData,
} from '@/lib/dashboard/types';

/* eslint-disable react/no-danger */

// ── Badges (return HTML strings, injected via dangerouslySetInnerHTML) ──
export function ShariahBadge({ status }: { status: string }) {
  return <span dangerouslySetInnerHTML={{ __html: shariahBadge(status) }} />;
}
export function DirectionBadge({ dir }: { dir: string }) {
  return <span dangerouslySetInnerHTML={{ __html: directionBadge(dir) }} />;
}
export function StatusBadge({ status }: { status: string }) {
  return <span dangerouslySetInnerHTML={{ __html: statusBadge(status) }} />;
}
export function AgentDot({ status }: { status: string }) {
  return <span dangerouslySetInnerHTML={{ __html: agentStatusDot(status) }} />;
}
export function HeatRing({ pctVal, cap, size = 96, stroke = 9 }: { pctVal: number; cap: number; size?: number; stroke?: number }) {
  return <span dangerouslySetInnerHTML={{ __html: heatRingSVG(pctVal, cap, size, stroke) }} />;
}

// ── Ticker ──────────────────────────────────────────────────────
export function Ticker({ items }: { items: WatchlistRowData[] }) {
  const renderItem = (w: WatchlistRowData, key: string | number) => {
    const cls = (w.chg ?? 0) > 0 ? 'up' : (w.chg ?? 0) < 0 ? 'down' : 'neutral';
    const blocked = w.shariah === 'haram' ? ' 🚫' : '';
    return (
      <div key={key} className="ticker-item">
        <b>{w.symbol}</b>
        {blocked}
        <span className="tprice">{fmtPrice(w.price)}</span>
        <span className={`tchg ${cls}`}>{pct(w.chg, 2)}</span>
      </div>
    );
  };

  return (
    <div className="ticker-wrap glass">
      <div className="ticker-track">
        {items.map((w, i) => renderItem(w, `a-${w.symbol}-${i}`))}
        {items.map((w, i) => renderItem(w, `b-${w.symbol}-${i}`))}
      </div>
    </div>
  );
}

// ── KPI ─────────────────────────────────────────────────────────
export function KPI({
  label,
  value,
  sub,
  tint,
  valueClass,
  subClass,
}: {
  label: string;
  value: string;
  sub?: string;
  tint?: string;
  valueClass?: string;
  subClass?: string;
}) {
  return (
    <div className={`kpi glass ${tint ? `tint-${tint}` : ''}`}>
      <div className="kpi-label">{label}</div>
      <div className={`kpi-val mono ${valueClass || ''}`} style={{ fontSize: '25px' }}>
        {value}
      </div>
      {sub && <div className={`kpi-sub ${subClass || ''}`}>{sub}</div>}
    </div>
  );
}

// ── Agent Card ───────────────────────────────────────────────────
export function AgentCard({ a, compact = false }: { a: AgentCardData; compact?: boolean }) {
  return (
    <div className={`agent-card glass tint-${a.color}`}>
      <div className="agent-head">
        <div className="agent-icon" style={{ background: `var(--${a.color}-soft)` }}>
          {a.icon}
        </div>
        <div>
          <div className="agent-name">{a.name}</div>
          <div className="agent-port">:{a.port}</div>
        </div>
      </div>
      <div className="agent-status-row">
        <AgentDot status={a.status} /> {agentStatusLabel(a.status)}
      </div>
      {!compact && (
        <div style={{ fontSize: '10.5px', color: 'var(--muted)', marginTop: '6px', lineHeight: '1.5' }}>{a.role}</div>
      )}
      <div className="agent-metric">
        <span>وقت التشغيل</span>
        <b>{a.uptime}%</b>
      </div>
      <div className="agent-metric">
        <span>زمن الاستجابة</span>
        <b>{a.resp}ms</b>
      </div>
      {!compact && (
        <>
          <div className="agent-metric">
            <span>آخر فحص</span>
            <b>{a.lastCheck}</b>
          </div>
          <div className="agent-metric">
            <span>فشل متتالٍ</span>
            <b className={a.fails > 0 ? 'text-amber' : 'text-mint'}>{a.fails}</b>
          </div>
        </>
      )}
    </div>
  );
}

// ── Position Row (overview open positions feed) ──────────────────
export function PositionRow({ t, onClick }: { t: TradeRowData; onClick: () => void }) {
  const pnl = t.current != null ? (t.current - t.entry) * t.qty : null;
  const pnlP = t.current != null ? ((t.current - t.entry) / t.entry) * 100 : null;
  const posSize = t.risk?.size || null;
  return (
    <div className="feed-item" style={{ cursor: 'pointer' }} onClick={onClick}>
      <div className="feed-icon" style={{ background: 'var(--azure-soft)', color: 'var(--azure)' }}>
        {symbolInitials(t.symbol)}
      </div>
      <div className="feed-body">
        <div className="feed-head">
          <span className="feed-title">{t.symbol}</span>
          <DirectionBadge dir={t.direction} />
          {posSize != null && (
            <span className="badge badge-azure" style={{ fontFamily: 'var(--mono)' }}>
              {money(posSize)}
            </span>
          )}
          <span className="feed-time">{t.opened}</span>
        </div>
        <div className="feed-detail">
          دخول {fmtPrice(t.entry)} · حالي {fmtPrice(t.current)} · الكمية {t.qty} · نتيجة {t.score}
        </div>
      </div>
      <div style={{ textAlign: 'left', flexShrink: 0 }}>
        <div className={`mono ${pnlClass(pnl)}`} style={{ fontWeight: 600, fontSize: '13px' }}>
          {money(pnl)}
        </div>
        <div className={`mono ${pnlClass(pnl)}`} style={{ fontSize: '10.5px' }}>
          {pct(pnlP, 2)}
        </div>
      </div>
    </div>
  );
}

// ── Report Feed Item ─────────────────────────────────────────────
export function ReportFeedItem({ r }: { r: ReportFeedItemData }) {
  let icon = '📊';
  let color = 'azure';
  let detailNode: React.ReactNode = null;

  if (r.kind === 'technical') {
    icon = '📈';
    color = 'azure';
    detailNode = (
      <span>
        RSI {r.rsi ?? '—'} · ADX {r.adx ?? '—'} · نمط {r.pattern ?? '—'} · اتجاه {r.trend ?? '—'} · ثقة {r.confidence ?? '—'}%
      </span>
    );
  } else if (r.kind === 'sentiment') {
    icon = '📰';
    color = 'violet';
    detailNode = (
      <span>
        {sentimentLabel(r.label || 'neutral')} ({(r.score ?? 0) > 0 ? '+' : ''}{r.score ?? 0}) · {r.news ?? 0} خبر · مصداقية {r.credibility ?? '—'}% · ثقة {r.confidence ?? '—'}%
      </span>
    );
  } else if (r.kind === 'shariah') {
    icon = '☾';
    color = 'mint';
    detailNode = (
      <span>
        <ShariahBadge status={r.status || 'unclassified'} /> طريقة {r.method ?? '—'} · ثقة {r.confidence ?? '—'}%
      </span>
    );
  }

  return (
    <div className="feed-item">
      <div className="feed-icon" style={{ background: `var(--${color}-soft)`, color: `var(--${color})` }}>
        {icon}
      </div>
      <div className="feed-body">
        <div className="feed-head">
          <span className="feed-title">{r.symbol}</span>
          <span className="badge badge-gray">{kindLabel(r.kind)}</span>
          <span className="feed-time">{r.time}</span>
        </div>
        <div className="feed-detail">
          {detailNode}
        </div>
        <div className="feed-detail" style={{ marginTop: '3px', fontWeight: 500, color: 'var(--text-dim)' }}>
          {r.action}
        </div>
      </div>
    </div>
  );
}

// ── Alert Feed Item ──────────────────────────────────────────────
export function AlertFeedItem({
  al,
  onToggleRead,
}: {
  al: AlertFeedItemData;
  onToggleRead?: () => void;
}) {
  const color = severityColor(al.sev);
  return (
    <div className="feed-item">
      <div className="feed-icon" style={{ background: `var(--${color}-soft)`, color: `var(--${color})` }}>
        {alertIcon(al.cat)}
      </div>
      <div className="feed-body">
        <div className="feed-head">
          <span className="feed-title">{al.title}</span>
          <span className="badge badge-gray">{categoryLabel(al.cat)}</span>
          {al.telegram && <span className="badge badge-azure">Telegram ✓</span>}
          {!al.read && <span className="badge badge-coral">جديد</span>}
          <span className="feed-time">{al.time}</span>
        </div>
        <div className="feed-detail">{al.msg}</div>
      </div>
      {onToggleRead && (
        <button className="btn btn-ghost btn-sm" onClick={onToggleRead} style={{ flexShrink: 0 }}>
          {al.read ? '↩' : '✓'}
        </button>
      )}
    </div>
  );
}

// ── Trade Row (trades table) ─────────────────────────────────────
export function TradeRow({
  t,
  onOpen,
  onEdit,
  onClose,
}: {
  t: TradeRowData;
  onOpen: () => void;
  onEdit?: () => void;
  onClose?: () => void;
}) {
  const isOpen = t.status === 'open';
  const pnl = isOpen ? (t.current != null ? (t.current - t.entry) * t.qty : null) : t.pnl;
  const pnlP = isOpen ? (t.current != null ? ((t.current - t.entry) / t.entry) * 100 : null) : t.pnlPct;
  const posSize = t.risk?.size || null;
  return (
    <tr className="clickable" onClick={onOpen}>
      <td>
        <b className="mono">{t.symbol}</b>
        <br />
        <span style={{ fontSize: '10px', color: 'var(--muted)' }}>{t.id}</span>
      </td>
      <td>
        <DirectionBadge dir={t.direction} />
      </td>
      <td>
        {isOpen ? (
          <StatusBadge status="open" />
        ) : (
          <span className="badge badge-gray">{closeReasonLabel(t.closeReason)}</span>
        )}
      </td>
      <td className="mono">{fmtPrice(t.entry)}</td>
      <td className="mono">{fmtPrice(t.current)}</td>
      <td className="mono" style={{ color: 'var(--azure)', fontWeight: 600 }}>
        {posSize != null ? money(posSize) : '—'}
      </td>
      <td className={`mono ${pnlClass(pnl)}`}>
        {money(pnl)}
        <br />
        <span style={{ fontSize: '10px' }}>{pct(pnlP, 2)}</span>
      </td>
      <td>
        <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
          <div className="prog" style={{ width: '44px' }}>
            <div
              className="prog-fill"
              style={{ width: `${Math.min(t.score, 100)}%`, background: t.score >= 62 ? 'var(--mint)' : 'var(--amber)' }}
            />
          </div>
          <span className="mono" style={{ fontSize: '11px' }}>
            {t.score}
          </span>
        </div>
      </td>
      <td className="mono">{t.rr != null ? t.rr.toFixed(2) : '—'}</td>
      <td style={{ fontSize: '11px', color: 'var(--muted)' }}>
        {isOpen ? t.opened : (t.closedAt || t.opened)}
      </td>
      <td onClick={(e) => e.stopPropagation()}>
        {isOpen && (
          <div className="btn-row">
            <button className="btn btn-sm" onClick={onEdit}>
              تعديل
            </button>
            <button className="btn btn-sm btn-danger" onClick={onClose}>
              إغلاق
            </button>
          </div>
        )}
      </td>
    </tr>
  );
}

// ── Watchlist Row ────────────────────────────────────────────────
export function WatchlistRow({
  w,
  onRemove,
}: {
  w: WatchlistRowData;
  onRemove: () => void;
}) {
  const chgCls = (w.chg ?? 0) > 0 ? 'up' : (w.chg ?? 0) < 0 ? 'down' : 'neutral';
  const cooldownLabel =
    w.cooldown > 0
      ? `🧊 ${Math.floor(w.cooldown / 60)}س ${w.cooldown % 60}د`
      : 'جاهز';
  const cooldownClass = w.cooldown > 0 ? 'badge-amber' : 'badge-mint';
  return (
    <tr>
      <td>
        <div className="sym-cell">
          <div className="sym-icon">{symbolInitials(w.symbol)}</div>
          <div>
            <b>{w.symbol}</b>
            <br />
            <span style={{ fontSize: '10.5px', color: 'var(--muted)' }}>{w.name}</span>
          </div>
        </div>
      </td>
      <td>
        <span className="badge badge-gray">{w.type === 'crypto' ? 'عملة رقمية' : 'سهم'}</span>
      </td>
      <td className="mono">{fmtPrice(w.price)}</td>
      <td className={`mono ${chgCls}`}>{pct(w.chg, 2)}</td>
      <td>
        <ShariahBadge status={w.shariah} />
        {w.reason && (
          <div style={{ fontSize: '10px', color: 'var(--muted)', maxWidth: '200px', marginTop: '3px' }}>{w.reason}</div>
        )}
      </td>
      <td style={{ fontSize: '11px', color: 'var(--muted)' }}>{w.method}</td>
      <td className="mono">{w.conf != null ? `${w.conf}%` : '—'}</td>
      <td style={{ fontSize: '11px', color: 'var(--muted)' }}>{w.lastScan}</td>
      <td>
        <span className={`badge ${cooldownClass}`}>{cooldownLabel}</span>
      </td>
      <td>
        <button className="btn btn-ghost btn-sm" onClick={onRemove} title="إزالة">
          🗑️
        </button>
      </td>
    </tr>
  );
}
