// MATS Dashboard — data adapter
// Maps existing hook return types → dashboard display shapes

import type {
  Trade,
  AgentStatus,
  AlertWithCategory,
  Portfolio,
  StatusSummary,
  EnhancedWatchlistItem,
} from '@/types';
import type {
  AgentCardData,
  AgentRuntimeStatus,
  WatchlistRowData,
  TradeRowData,
  ReportFeedItemData,
  AlertFeedItemData,
  PortfolioData,
  PeriodPerformanceData,
} from './types';
import { agentMetaFor, HEAT_CAP, MAX_POSITIONS, DAILY_LOSS_THRESHOLD, INITIAL_CAPITAL } from './constants';
import { timeAgo } from './helpers';

/* eslint-disable @typescript-eslint/no-explicit-any */

// ── AGENTS ───────────────────────────────────────────────────────
export function mapAgents(agents: AgentStatus[]): AgentCardData[] {
  return agents.map((a) => {
    const meta = agentMetaFor(a.agentName);
    const status = normalizeAgentStatus(a.status);
    return {
      name: a.agentName,
      port: meta.port,
      role: meta.role,
      icon: meta.icon,
      color: meta.color,
      status,
      uptime: a.uptimePct ?? 0,
      resp: a.responseTimeMs ?? 0,
      lastCheck: a.lastSeen ? timeAgo(a.lastSeen) : '—',
      fails: a.consecutiveFailures ?? 0,
    };
  });
}

function normalizeAgentStatus(s: string): AgentRuntimeStatus {
  if (s === 'running') return 'running';
  if (s === 'degraded') return 'degraded';
  if (s === 'error') return 'degraded'; // map error → degraded for display
  if (s === 'stopped') return 'stopped';
  return 'stopped';
}

// ── WATCHLIST ────────────────────────────────────────────────────
// priceMap: symbol → { price, chg } fetched separately from technical_reports
export function mapWatchlist(
  items: EnhancedWatchlistItem[],
  priceMap: Record<string, { price: number | null; chg: number | null }> = {},
): WatchlistRowData[] {
  return items.map((w) => {
    const priceInfo = priceMap[w.symbol] || { price: null, chg: null };
    const cooldownSeconds = computeCooldownSeconds(w.cooldown);
    return {
      symbol: w.symbol,
      name: w.name,
      type: w.assetType === 'crypto' ? 'crypto' : 'stock',
      price: priceInfo.price,
      chg: priceInfo.chg,
      shariah: w.shariahStatus,
      method: w.shariahMethod || '—',
      reason: w.shariahReason || w.cooldown?.reason || '',
      conf: w.shariahConfidence ?? w.technicalConfidence ?? w.sentimentConfidence ?? null,
      scan: w.scanIntervalMinutes ?? 15,
      lastScan: w.lastScannedAt ? timeAgo(w.lastScannedAt) : '—',
      cooldown: cooldownSeconds,
      priority: priorityLabel(w.priority, w.cooldown?.isBlocked ?? false, w.shariahStatus),
    };
  });
}

function computeCooldownSeconds(cd: EnhancedWatchlistItem['cooldown']): number {
  if (!cd?.isBlocked || !cd.unblocksAt) return 0;
  const remaining = new Date(cd.unblocksAt).getTime() - Date.now();
  return remaining > 0 ? Math.floor(remaining / 1000) : 0;
}

function priorityLabel(priority: number, blocked: boolean, shariah: string): string {
  if (blocked) return 'محجوب';
  if (shariah === 'haram') return 'محجوب';
  if (priority >= 7) return 'عالية';
  if (priority >= 4) return 'متوسطة';
  return 'منخفضة';
}

// ── TRADES ───────────────────────────────────────────────────────
export function mapTrades(trades: Trade[]): TradeRowData[] {
  return trades.map((t) => {
    const isOpen = t.status === 'open';
    const direction: 'buy' | 'sell' = t.side === 'long' ? 'buy' : 'sell';
    const current = isOpen ? (t.currentPrice ?? t.entryPrice) : (t.exitPrice ?? t.currentPrice ?? null);
    const pnl = isOpen
      ? (t.currentPrice !== undefined && t.pnl !== undefined ? t.pnl : null)
      : (t.pnl ?? t.realizedPnl ?? null);
    const pnlPct = isOpen ? t.unrealizedPnlPct ?? null : t.pnlPct ?? null;
    const rr = computeRR(t.entryPrice, t.stopLoss ?? null, t.takeProfit ?? null);

    return {
      id: t.id,
      symbol: t.symbol,
      type: 'crypto',
      direction,
      status: (t.status === 'open' ? 'open' : t.status === 'cancelled' ? 'cancelled' : 'closed') as
        | 'open'
        | 'closed'
        | 'cancelled',
      entry: t.entryPrice,
      current,
      qty: t.quantity,
      sl: t.stopLoss ?? null,
      slOriginal: numeric(t.riskAssessment?.stop_loss) ?? null,
      version: t.version ?? null,
      tp1: numeric(t.raw?.tp1_price) ?? numeric(t.raw?.tp1) ?? t.takeProfit ?? null,
      tp2: numeric(t.raw?.tp2_price) ?? numeric(t.raw?.tp2) ?? null,
      tp3: numeric(t.raw?.tp3) ?? null,
      tp1Hit: t.tp1Hit ?? false,
      tp2Hit: t.tp2Hit ?? false,
      score: t.decisionScore ?? 0,
      rr,
      opened: t.openedAt ? timeAgo(t.openedAt) : '—',
      regime: stringOrNull(t.raw?.market_regime_at_entry) ?? null,
      mtfAligned: t.mtfAlignmentScore !== undefined && t.mtfAlignmentScore !== null ? t.mtfAlignmentScore >= 0.6 : undefined,
      correlation: numeric(t.raw?.correlation) ?? null,
      technical: {
        rsi: numeric(t.technicalReport?.rsi),
        macd: macdLabel(t.technicalReport),
        adx: numeric(t.technicalReport?.adx),
        confidence: numeric(t.technicalReport?.confidence),
        direction: stringOrNull(t.technicalReport?.direction),
        trend: stringOrNull(t.technicalReport?.trend_strength) ?? trendLabel(numeric(t.technicalReport?.adx)),
      },
      sentiment: {
        score: numeric(t.sentimentReport?.sentiment_score),
        label: stringOrNull(t.sentimentReport?.sentiment) ?? 'neutral',
        confidence: numeric(t.sentimentReport?.confidence),
        news: numeric(t.sentimentReport?.news_count) ?? 0,
        credibility: numeric(t.sentimentReport?.avg_credibility),
      },
      shariah: {
        status: (stringOrNull(t.shariahClassification?.status) as 'halal' | 'haram' | 'unclassified') ?? 'unclassified',
        method: stringOrNull(t.shariahClassification?.classification_method) ?? '—',
        confidence: numeric(t.shariahClassification?.confidence),
      },
      risk: {
        size: numeric(t.riskAssessment?.recommended_capital) ?? t.capitalAtRisk ?? 0,
        kelly: numeric(t.riskAssessment?.position_size_pct) ?? 0,
        heat: numeric(t.riskAssessment?.portfolio_heat_pct) ?? 0,
        method: stringOrNull(t.riskAssessment?.sl_method) ?? 'Kelly-adjusted',
      },
      smartExit: {
        score: numeric(t.smartExitSignal?.signal_score) ?? t.riskScore ?? 0,
        action: stringOrNull(t.smartExitSignal?.recommendation) ?? (t.smartExitTriggered ? 'EXIT NOW' : 'HOLD'),
      },
      rationale: t.decisionRationale ?? '—',
      closeReason: t.closeReason ?? null,
      pnl,
      pnlPct,
      closedAt: t.closedAt ? timeAgo(t.closedAt) : undefined,
      rawOpenedAt: t.openedAt,
      rawClosedAt: t.closedAt ?? null,
      partialCloses: (t.partialCloses || []).map(mapPartialClose),
      modifications: (t.modifications || []).map(mapModification),
      aiWhyWrong: stringOrNull(t.raw?.ai_why_wrong),
      marketRegime: stringOrNull(t.raw?.market_regime),
      vwapSignal: stringOrNull(t.raw?.vwap_signal),
    };
  });
}

export function computePeriodPerformance(
  trades: TradeRowData[],
  days: number,
  periodLabel: string,
): PeriodPerformanceData {
  const cutoff = new Date(Date.now() - days * 24 * 60 * 60 * 1000);

  const openedInPeriod = trades.filter((t) => {
    if (!t.rawOpenedAt) return true;
    return new Date(t.rawOpenedAt) >= cutoff;
  });

  const closedInPeriod = trades.filter((t) => {
    if (t.status !== 'closed') return false;
    const dateStr = t.rawClosedAt || t.rawOpenedAt;
    if (!dateStr) return true;
    return new Date(dateStr) >= cutoff;
  });

  const winningTrades = closedInPeriod.filter((t) => (t.pnl ?? 0) > 0).length;
  const losingTrades = closedInPeriod.filter((t) => (t.pnl ?? 0) < 0).length;
  const closedCount = closedInPeriod.length;
  const winRatePct = closedCount > 0 ? (winningTrades / closedCount) * 100 : 0;
  const totalPnl = closedInPeriod.reduce((sum, t) => sum + (t.pnl ?? 0), 0);

  return {
    periodLabel,
    days,
    totalTradesOpened: openedInPeriod.length,
    winningTrades,
    losingTrades,
    winRatePct,
    totalPnl,
  };
}

function numeric(value: unknown): number | null {
  return value === null || value === undefined || value === '' ? null : Number(value);
}

function stringOrNull(value: unknown): string | null {
  return typeof value === 'string' && value.length > 0 ? value : null;
}

function macdLabel(report: Record<string, unknown> | null | undefined): string {
  const hist = numeric(report?.macd_histogram);
  if (hist === null) return '—';
  return hist > 0 ? 'صاعد' : hist < 0 ? 'هابط' : 'محايد';
}

function mapPartialClose(row: Record<string, unknown>) {
  return {
    id: row.id as string,
    closeType: (row.close_type as string) || '—',
    quantity: numeric(row.quantity),
    closePrice: numeric(row.close_price),
    pnl: numeric(row.pnl),
    pnlPct: numeric(row.pnl_pct),
    notes: stringOrNull(row.notes),
    closedAt: row.closed_at ? timeAgo(row.closed_at as string) : '—',
  };
}

function mapModification(row: Record<string, unknown>) {
  return {
    id: row.id as string,
    field: (row.field_modified as string) || '—',
    oldValue: row.old_value ?? { stop_loss: row.old_stop_loss, take_profit: row.old_take_profit },
    newValue: row.new_value ?? { stop_loss: row.new_stop_loss, take_profit: row.new_take_profit },
    rationale: stringOrNull(row.rationale) ?? stringOrNull(row.operator_rationale),
    modifiedAt: row.modified_at ? timeAgo(row.modified_at as string) : '—',
  };
}

function computeRR(entry: number, sl: number | null, tp: number | null): number | null {
  if (!sl || !tp) return null;
  const risk = Math.abs(entry - sl);
  const reward = Math.abs(tp - entry);
  if (risk === 0) return null;
  return reward / risk;
}

// ── ALERTS ───────────────────────────────────────────────────────
export function mapAlerts(alerts: AlertWithCategory[]): AlertFeedItemData[] {
  return alerts.map((a) => ({
    id: a.id,
    sev: a.severity,
    cat: a.category,
    title: a.title || 'تنبيه',
    msg: a.message,
    time: timeAgo(a.createdAt),
    telegram: a.telegramSent ?? false,
    read: a.read,
  }));
}

// ── PORTFOLIO ────────────────────────────────────────────────────
export function mapPortfolio(
  portfolio: Portfolio | null,
  summary: StatusSummary | null,
  activeCooldowns = 0,
): PortfolioData {
  const initial = portfolio?.initialCapital ?? INITIAL_CAPITAL;
  const balance = portfolio?.balance ?? summary?.portfolioBalance ?? initial;
  const totalPnl = portfolio?.totalPnl ?? summary?.pnlToday ?? 0;
  const dailyPnl = portfolio?.dailyPnl ?? summary?.pnlToday ?? 0;
  const deployed = summary?.capitalDeployed ?? 0;
  const openPositions = summary?.openPositions ?? 0;
  const heatPct = summary?.capitalPct ?? 0;

  return {
    initial,
    cash: balance - deployed,
    deployed,
    equity: balance,
    dailyPnl,
    totalPnl,
    totalPnlPct: initial > 0 ? (totalPnl / initial) * 100 : 0,
    heatPct: Math.round(heatPct * 10) / 10,
    heatCap: HEAT_CAP,
    circuitBreaker: portfolio?.isTradingHalted ?? summary?.circuitBreakerActive ?? false,
    manualPause: portfolio?.isTradingPaused ?? false,
    haltReason: portfolio?.haltReason ?? null,
    pauseReason: portfolio?.pauseReason ?? null,
    dailyLossThreshold: DAILY_LOSS_THRESHOLD,
    openPositions,
    maxPositions: MAX_POSITIONS,
    activeCooldowns,
  };
}

// ── REPORTS ──────────────────────────────────────────────────────
// Built from raw technical_reports / sentiment_reports / shariah_classifications rows
export function mapReportFeed(
  techReports: any[],
  sentimentReports: any[],
  shariahReports: any[],
  limit = 15,
): ReportFeedItemData[] {
  const items: ReportFeedItemData[] = [];

  for (const r of techReports) {
    items.push({
      time: timeAgo(r.created_at),
      symbol: r.symbol,
      kind: 'technical',
      rsi: r.rsi ?? null,
      adx: r.adx ?? null,
      pattern: r.pattern_score !== null && r.pattern_score !== undefined ? `${r.pattern_score >= 0 ? '+' : ''}${r.pattern_score.toFixed(2)}` : '—',
      trend: trendLabel(r.trend_strength ?? r.adx),
      direction: r.direction ?? null,
      confidence: r.confidence ?? null,
      action: reportAction(r.direction, r.confidence, r.adx),
      aiWhyWrong: r.ai_why_wrong ?? null,
      marketRegime: r.market_regime ?? null,
      vwapSignal: r.vwap_signal ?? null,
      aiSummary: r.ai_summary ?? null,
    });
  }

  for (const r of sentimentReports) {
    items.push({
      time: timeAgo(r.created_at),
      symbol: r.symbol,
      kind: 'sentiment',
      score: r.sentiment_score ?? null,
      label: r.sentiment ?? 'neutral',
      news: r.news_count ?? 0,
      credibility: r.avg_credibility ?? null,
      confidence: r.confidence ?? null,
      action: '—',
      aiSummary: r.ai_summary ?? null,
    });
  }

  for (const r of shariahReports) {
    items.push({
      time: timeAgo(r.shariah_last_checked ?? r.created_at),
      symbol: r.symbol,
      kind: 'shariah',
      status: r.shariah_status ?? r.status,
      method: shariahMethodLabel(r.classification_method ?? r.method),
      confidence: r.confidence ?? null,
      action: r.shariah_status === 'halal' || r.status === 'halal' ? '✅ مسموح' : '⛔ محجوب',
    });
  }

  // preserve insertion order; caller can sort by original created_at
  return items.slice(0, limit);
}

function trendLabel(adx: number | null | undefined): string {
  if (adx === null || adx === undefined) return '—';
  if (adx >= 25) return 'قوي';
  if (adx >= 15) return 'متوسط';
  return 'ضعيف';
}

function reportAction(direction: string | null, confidence: number | null, adx: number | null | undefined): string {
  if (direction === 'bullish' && (confidence ?? 0) >= 62 && (adx ?? 12) >= 12) return '✅ صفقة محتملة';
  if (direction === 'bearish') return 'HOLD — اتجاه هابط';
  if ((adx ?? 12) < 12) return 'HOLD — ADX أقل من 12';
  return 'HOLD — دون الحد الأدنى';
}

function shariahMethodLabel(method: string | null | undefined): string {
  if (!method) return '—';
  return (
    {
      static_list: 'قائمة ثابتة',
      financial_filter: 'فلتر مالي',
      ai_classified: 'ذكاء اصطناعي',
      data_unavailable: 'بيانات غير متوفرة',
      known_halal_bypass: 'قائمة حلال',
      manual: 'يدوي',
      default: 'افتراضي',
    } as Record<string, string>
  )[method] || method;
}
