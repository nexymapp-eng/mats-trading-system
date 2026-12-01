'use client';

import type { Trade } from '@/types';
import { formatCurrency, formatDateTime } from '@/lib/utils/format';
import { Badge } from '@/components/ui/Badge';

interface TradesTableProps {
  trades: Trade[];
  onTradeClick?: (trade: Trade) => void;
}

export function TradesTable({ trades, onTradeClick }: TradesTableProps) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left">
        <thead className="border-b border-gray-200 dark:border-gray-700">
          <tr className="text-sm text-gray-500 dark:text-gray-400">
            <th className="px-4 py-3 font-medium">Symbol</th>
            <th className="px-4 py-3 font-medium">Side</th>
            <th className="px-4 py-3 font-medium text-right">Entry</th>
            <th className="px-4 py-3 font-medium text-right">Entry Amount</th>
            <th className="px-4 py-3 font-medium text-right">Current/Exit</th>
            <th className="px-4 py-3 font-medium text-right">Qty</th>
            <th className="px-4 py-3 font-medium text-right">Risk Score</th>
            <th className="px-4 py-3 font-medium text-right">Capital at Risk</th>
            <th className="px-4 py-3 font-medium text-right">P&amp;L</th>
            <th className="px-4 py-3 font-medium text-right">PnL %</th>
            <th className="px-4 py-3 font-medium">Flags</th>
            <th className="px-4 py-3 font-medium">Outcome</th>
            <th className="px-4 py-3 font-medium">Closed At</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-gray-200 dark:divide-gray-700">
          {(trades ?? []).map((trade) => (
            <tr
              key={trade.id}
              onClick={() => onTradeClick?.(trade)}
              className="cursor-pointer hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
            >
              <td className="px-4 py-3 font-medium">{trade.symbol}</td>
              <td className="px-4 py-3">
                <Badge variant={trade.side === 'long' ? 'success' : 'danger'}>
                  {trade.side?.toUpperCase() || 'UNKNOWN'}
                </Badge>
              </td>
              <td className="px-4 py-3 text-right tabular-nums">
                {formatCurrency(trade.entryPrice || 0)}
              </td>
              <td className="px-4 py-3 text-right tabular-nums font-medium">
                {trade.entryAmount ? formatCurrency(trade.entryAmount) : '—'}
              </td>
              <td className="px-4 py-3 text-right tabular-nums">
                {trade.status === 'open' && trade.currentPrice ? (
                  <span className={`font-medium ${trade.priceDirection === 'up' ? 'text-green-500' : trade.priceDirection === 'down' ? 'text-red-500' : 'text-gray-900 dark:text-gray-100'}`}>
                    {formatCurrency(trade.currentPrice)}
                  </span>
                ) : (
                  trade.exitPrice ? formatCurrency(trade.exitPrice) : '—'
                )}
              </td>
              <td className="px-4 py-3 text-right tabular-nums">
                {trade.quantity || 0}
              </td>
              <td className="px-4 py-3 text-right tabular-nums">
                {trade.riskScore !== null && trade.riskScore !== undefined
                  ? trade.riskScore.toFixed(1)
                  : '—'}
              </td>
              <td className="px-4 py-3 text-right tabular-nums">
                {trade.capitalAtRisk !== null && trade.capitalAtRisk !== undefined
                  ? formatCurrency(trade.capitalAtRisk)
                  : '—'}
              </td>
              <td
                className={`px-4 py-3 text-right tabular-nums font-medium ${
                  (trade.pnl || 0) >= 0
                    ? 'text-green-600 dark:text-green-400'
                    : 'text-red-600 dark:text-red-400'
                }`}
              >
                {formatCurrency(trade.pnl || 0)}
              </td>
              <td
                className={`px-4 py-3 text-right tabular-nums text-sm font-medium ${
                  (trade.pnlPct ?? 0) >= 0
                    ? 'text-green-600 dark:text-green-400'
                    : 'text-red-600 dark:text-red-400'
                }`}
              >
                {trade.pnlPct != null ? `${trade.pnlPct >= 0 ? '+' : ''}${trade.pnlPct.toFixed(2)}%` : '—'}
              </td>
              <td className="px-4 py-3">
                <div className="flex flex-wrap gap-1 items-center">
                  {trade.smartExitTriggered && (
                    <Badge variant="danger">Smart Exit</Badge>
                  )}
                  {trade.realizedPnl && trade.realizedPnl > 0 ? (
                    <span className="text-xs font-medium text-green-600 dark:text-green-400">Locked: +${trade.realizedPnl.toFixed(2)}</span>
                  ) : null}
                  {trade.tp1Hit && <Badge variant="success">TP1 ✅</Badge>}
                  {trade.tp2Hit && <Badge variant="success">TP2 ✅</Badge>}
                  {trade.trailingStopActive && <Badge variant="warning">Trailing 🔄</Badge>}
                  {trade.mtfAlignmentScore !== undefined && trade.mtfAlignmentScore !== null && (
                    <Badge variant="info">MTF: {trade.mtfAlignmentScore}%</Badge>
                  )}
                  {!trade.smartExitTriggered && !trade.realizedPnl && !trade.tp1Hit && !trade.tp2Hit && !trade.trailingStopActive && (trade.mtfAlignmentScore === undefined || trade.mtfAlignmentScore === null) && '—'}
                </div>
              </td>
              <td className="px-4 py-3">
                {trade.outcome ? (
                  <Badge variant={trade.outcome === 'win' ? 'success' : 'danger'}>
                    {trade.outcome?.toUpperCase() || ''}
                  </Badge>
                ) : (
                  '—'
                )}
              </td>
              <td className="px-4 py-3 text-sm text-gray-600 dark:text-gray-400">
                {trade.closedAt ? formatDateTime(trade.closedAt) : '—'}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
