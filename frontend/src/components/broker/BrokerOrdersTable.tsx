'use client';

import type { BrokerPosition } from '@/hooks/useBrokerStatus';

interface BrokerOrdersTableProps {
  positions: BrokerPosition[];
  isLoading: boolean;
}

function PnlCell({ value }: { value: number }) {
  const color =
    value > 0
      ? 'text-emerald-600 dark:text-emerald-400'
      : value < 0
      ? 'text-red-600 dark:text-red-400'
      : 'text-gray-500';
  return (
    <span className={`font-medium tabular-nums ${color}`}>
      {value >= 0 ? '+' : ''}
      {value.toFixed(2)}
    </span>
  );
}

function SideBadge({ side }: { side: string }) {
  const isLong = side.toLowerCase() === 'buy' || side.toLowerCase() === 'long';
  return (
    <span
      className={`inline-block px-2 py-0.5 rounded text-xs font-semibold ${
        isLong
          ? 'bg-emerald-100 text-emerald-700 dark:bg-emerald-900/40 dark:text-emerald-400'
          : 'bg-red-100 text-red-700 dark:bg-red-900/40 dark:text-red-400'
      }`}
    >
      {side.toUpperCase()}
    </span>
  );
}

export function BrokerOrdersTable({ positions, isLoading }: BrokerOrdersTableProps) {
  return (
    <div className="bg-white dark:bg-gray-800 rounded-xl border border-gray-200 dark:border-gray-700 shadow-sm overflow-hidden">
      {/* Header */}
      <div className="px-5 py-4 border-b border-gray-200 dark:border-gray-700 flex items-center justify-between">
        <div>
          <h2 className="text-base font-semibold text-gray-900 dark:text-gray-100">
            IBKR Live Positions
          </h2>
          <p className="text-xs text-gray-500 dark:text-gray-400 mt-0.5">
            Real-time positions from IBKR Gateway
          </p>
        </div>
        <span className="text-xs text-gray-400 tabular-nums">
          {positions.length} position{positions.length !== 1 ? 's' : ''}
        </span>
      </div>

      {isLoading ? (
        <div className="flex items-center justify-center py-16 text-gray-400 text-sm">
          <svg className="animate-spin w-5 h-5 mr-2" fill="none" viewBox="0 0 24 24">
            <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
            <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8v8z" />
          </svg>
          Loading positions…
        </div>
      ) : positions.length === 0 ? (
        <div className="flex flex-col items-center justify-center py-16 text-gray-400">
          <svg className="w-10 h-10 mb-3 opacity-40" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5}
              d="M9 17v-2m3 2v-4m3 4v-6m2 10H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
          </svg>
          <p className="text-sm">No open IBKR positions</p>
          <p className="text-xs mt-1 text-gray-300 dark:text-gray-600">
            Positions will appear here when live trading is active
          </p>
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="bg-gray-50 dark:bg-gray-700/50 text-xs uppercase tracking-wide text-gray-500 dark:text-gray-400">
                <th className="px-5 py-3 text-left font-medium">Symbol</th>
                <th className="px-5 py-3 text-left font-medium">Side</th>
                <th className="px-5 py-3 text-right font-medium">Qty</th>
                <th className="px-5 py-3 text-right font-medium">Avg Cost</th>
                <th className="px-5 py-3 text-right font-medium">Mkt Value</th>
                <th className="px-5 py-3 text-right font-medium">Unrealized P&L</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100 dark:divide-gray-700">
              {positions.map((pos, i) => (
                <tr
                  key={`${pos.symbol}-${i}`}
                  className="hover:bg-gray-50 dark:hover:bg-gray-700/40 transition-colors"
                >
                  <td className="px-5 py-3.5 font-semibold text-gray-900 dark:text-gray-100">
                    {pos.symbol}
                  </td>
                  <td className="px-5 py-3.5">
                    <SideBadge side={pos.side} />
                  </td>
                  <td className="px-5 py-3.5 text-right tabular-nums text-gray-700 dark:text-gray-300">
                    {pos.quantity}
                  </td>
                  <td className="px-5 py-3.5 text-right tabular-nums text-gray-700 dark:text-gray-300">
                    ${pos.avg_cost.toFixed(4)}
                  </td>
                  <td className="px-5 py-3.5 text-right tabular-nums text-gray-700 dark:text-gray-300">
                    ${pos.market_value.toFixed(2)}
                  </td>
                  <td className="px-5 py-3.5 text-right">
                    <PnlCell value={pos.unrealized_pnl} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
