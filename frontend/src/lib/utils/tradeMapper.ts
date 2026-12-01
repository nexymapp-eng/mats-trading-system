import type { Trade } from '@/types';

export function buildTrade(
  item: Record<string, unknown>,
  riskScore: number | null
): Trade {
  const pnl = Number(item.pnl || 0);
  const quantity = Number(item.quantity || 0);
  // After a partial close the remaining exposure is `remaining_quantity`, not
  // the original size. PnL% and capital-at-risk must use it, otherwise both
  // are overstated for partially closed positions. Fully closed trades store
  // remaining_quantity = 0, so fall back to the original quantity there.
  const remainingQuantity = Number(item.remaining_quantity ?? item.quantity ?? 0) || 0;
  const positionQuantity =
    item.status !== 'closed' && remainingQuantity > 0 ? remainingQuantity : quantity;
  const entryPrice = Number(item.entry_price || 0);
  const stopLoss = item.stop_loss ? Number(item.stop_loss) : null;
  const capitalAtRisk =
    stopLoss !== null ? positionQuantity * Math.abs(entryPrice - stopLoss) : null;
  const entryAmount = entryPrice * positionQuantity;
  const pnlPct = entryAmount > 0 ? (pnl / entryAmount) * 100 : null;
  const riskAssessment = asObject(item.risk_assessments) || asObject(item.risk_assessment) || null;
  const smartExitRows = asArray(item.smart_exit_signals);
  const latestSmartExit = smartExitRows[0] || asObject(item.smart_exit_signal) || null;
  const partialCloses = asArray(item.trade_partial_closes);
  const modifications = asArray(item.trade_modifications);

  return {
    id: item.id as string,
    symbol: item.symbol as string,
    side: item.direction === 'buy' ? 'long' : 'short',
    entryPrice,
    exitPrice: item.exit_price ? Number(item.exit_price) : null,
    quantity,
    stopLoss,
    takeProfit: item.take_profit ? Number(item.take_profit) : null,
    pnl,
    outcome: pnl > 0 ? 'win' : pnl < 0 ? 'loss' : null,
    technicalReportId: item.technical_report_id as string | null,
    sentimentReportId: item.sentiment_report_id as string | null,
    shariahCheckId: item.shariah_check_id as string | null,
    decisionScore: item.decision_score ? Number(item.decision_score) : null,
    decisionRationale: item.decision_rationale as string | null,
    status: item.status as string,
    version: item.version ? Number(item.version) : null,
    riskAssessmentId: item.risk_assessment_id as string | null,
    riskScore: riskScore ?? numericOrNull(riskAssessment?.risk_score),
    smartExitTriggered: Boolean(item.smart_exit_triggered || latestSmartExit?.triggered_exit),
    smartExitSignalId: item.smart_exit_signal_id as string | null,
    closeReason: item.close_reason as string | null,
    capitalAtRisk,
    openedAt: item.opened_at as string,
    closedAt: item.closed_at as string | null,
    realizedPnl: item.realized_pnl ? Number(item.realized_pnl) : undefined,
    tp1Hit: Boolean(item.tp1_hit),
    tp2Hit: Boolean(item.tp2_hit),
    trailingStopActive: Boolean(item.trailing_stop_active),
    mtfAlignmentScore: item.mtf_alignment_score !== null && item.mtf_alignment_score !== undefined ? Number(item.mtf_alignment_score) : undefined,
    entryAmount,
    pnlPct,
    raw: item,
    riskAssessment,
    smartExitSignal: latestSmartExit,
    partialCloses,
    modifications,
    technicalReport: asObject(item.technical_reports) || null,
    sentimentReport: asObject(item.sentiment_reports) || null,
    shariahClassification: asObject(item.shariah_classifications) || null,
  };
}

function asObject(value: unknown): Record<string, unknown> | null {
  if (Array.isArray(value)) return (value[0] as Record<string, unknown>) || null;
  return value && typeof value === 'object' ? (value as Record<string, unknown>) : null;
}

function asArray(value: unknown): Record<string, unknown>[] {
  return Array.isArray(value) ? (value as Record<string, unknown>[]) : [];
}

function numericOrNull(value: unknown): number | null {
  return value === null || value === undefined ? null : Number(value);
}

export function applyLivePrice<T extends Trade>(trade: T, priceInfo: Record<string, unknown>): T {
  return {
    ...trade,
    currentPrice: priceInfo.current_price as number,
    // `??` (not `||`) so an unrealized PnL of exactly 0 at breakeven is
    // displayed instead of falling back to the stale trade.pnl.
    pnl: (priceInfo.unrealized_pnl as number | undefined) ?? trade.pnl,
    unrealizedPnlPct: priceInfo.unrealized_pnl_pct as number | undefined,
    distanceToSlPct: priceInfo.distance_to_sl_pct as number | undefined,
    distanceToTpPct: priceInfo.distance_to_tp_pct as number | undefined,
    priceDirection: priceInfo.price_direction as 'up' | 'down' | undefined,
  };
}
