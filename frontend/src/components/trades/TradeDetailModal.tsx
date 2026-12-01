'use client';

import { useEffect, useCallback } from 'react';
import type { Trade } from '@/types';
import { formatCurrency, formatDateTime } from '@/lib/utils/format';
import { Badge } from '@/components/ui/Badge';
import { TradeExplanation } from './TradeExplanation';

interface TradeDetailModalProps {
  trade: Trade | null;
  onClose: () => void;
  onCloseTrade?: (tradeId: string) => void;
  onOpenModifyModal?: (trade: Trade) => void;
}

export function TradeDetailModal({ trade, onClose, onCloseTrade, onOpenModifyModal }: TradeDetailModalProps) {
  const handleKeyDown = useCallback(
    (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        onClose();
      }
    },
    [onClose]
  );

  useEffect(() => {
    if (trade) {
      document.addEventListener('keydown', handleKeyDown);
      document.body.style.overflow = 'hidden';
    }

    return () => {
      document.removeEventListener('keydown', handleKeyDown);
      document.body.style.overflow = 'unset';
    };
  }, [trade, handleKeyDown]);

  if (!trade) return null;

  const handleBackdropClick = (e: React.MouseEvent) => {
    if (e.target === e.currentTarget) {
      onClose();
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 backdrop-blur-sm"
      onClick={handleBackdropClick}
    >
      <div className="w-full max-w-2xl max-h-[90vh] overflow-y-auto bg-card rounded-xl shadow-modal">
        {/* Header */}
        <div className="flex items-center justify-between px-6 py-4 border-b border-boundary">
          <div className="flex items-center gap-3">
            <h2 className="text-xl font-bold text-gray-900 dark:text-gray-100">
              {trade.symbol}
            </h2>
            <Badge variant={trade.side === 'long' ? 'success' : 'danger'}>
              {trade.side?.toUpperCase() || 'UNKNOWN'}
            </Badge>
            {trade.outcome && (
              <Badge variant={trade.outcome === 'win' ? 'success' : 'danger'}>
                {trade.outcome?.toUpperCase() || 'UNKNOWN'}
              </Badge>
            )}
          </div>
          <div className="flex items-center gap-2">
            {trade.status === 'open' && (
              <>
                {onOpenModifyModal && (
                  <button
                    onClick={() => onOpenModifyModal(trade)}
                    className="px-3 py-1.5 text-sm font-medium text-blue-700 bg-blue-100 hover:bg-blue-200 dark:text-blue-100 dark:bg-blue-900/40 dark:hover:bg-blue-900/60 rounded-lg transition-all duration-normal ease-out-expo"
                  >
                    Modify
                  </button>
                )}
                {onCloseTrade && (
                  <button
                    onClick={() => onCloseTrade(trade.id)}
                    className="px-3 py-1.5 text-sm font-medium text-white bg-red-600 hover:bg-red-700 rounded-lg transition-all duration-normal ease-out-expo"
                  >
                    Close Position
                  </button>
                )}
              </>
            )}
            <button
              onClick={onClose}
              className="p-2 text-gray-400 hover:text-gray-600 dark:hover:text-gray-200 transition-all duration-normal ease-out-expo"
              aria-label="Close modal"
            >
              <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
              </svg>
            </button>
          </div>
        </div>

        {/* Content */}
        <div className="p-6 space-y-6">
          {/* Price & Quantity */}
          <div className="grid grid-cols-2 gap-4">
            <div>
              <p className="text-sm text-gray-500 dark:text-gray-400">Entry Price</p>
              <p className="text-lg font-semibold text-gray-900 dark:text-gray-100 tabular-nums">
                {formatCurrency(trade.entryPrice)}
              </p>
            </div>
            <div>
              <p className="text-sm text-gray-500 dark:text-gray-400">Current/Exit Price</p>
              <p className="text-lg font-semibold text-gray-900 dark:text-gray-100 tabular-nums">
                {trade.status === 'open' && trade.currentPrice
                  ? formatCurrency(trade.currentPrice)
                  : trade.exitPrice ? formatCurrency(trade.exitPrice) : '—'}
              </p>
            </div>
            <div>
              <p className="text-sm text-gray-500 dark:text-gray-400">Quantity</p>
              <p className="text-lg font-semibold text-gray-900 dark:text-gray-100 tabular-nums">
                {trade.quantity}
              </p>
            </div>
            <div>
              <p className="text-sm text-gray-500 dark:text-gray-400">P&L</p>
              <p
                className={`text-lg font-bold tabular-nums ${
                  (trade.pnl || 0) >= 0
                    ? 'text-green-600 dark:text-green-400'
                    : 'text-red-600 dark:text-red-400'
                }`}
              >
                {formatCurrency(trade.pnl || 0)}
              </p>
            </div>
          </div>

          {/* SL / TP */}
          <div className="grid grid-cols-2 gap-4">
            <div>
              <p className="text-sm text-gray-500 dark:text-gray-400">Stop Loss</p>
              <div className="flex items-center gap-2">
                <p className="text-lg font-semibold text-gray-900 dark:text-gray-100 tabular-nums">
                  {trade.stopLoss ? formatCurrency(trade.stopLoss) : '—'}
                </p>
                {trade.status === 'open' && trade.distanceToSlPct !== undefined && (
                  <span className="text-xs font-medium text-red-600 bg-red-100 px-1.5 py-0.5 rounded-full">
                    {trade.distanceToSlPct.toFixed(1)}% away
                  </span>
                )}
              </div>
            </div>
            <div>
              <p className="text-sm text-gray-500 dark:text-gray-400">Take Profit</p>
              <div className="flex items-center gap-2">
                <p className="text-lg font-semibold text-gray-900 dark:text-gray-100 tabular-nums">
                  {trade.takeProfit ? formatCurrency(trade.takeProfit) : '—'}
                </p>
                {trade.status === 'open' && trade.distanceToTpPct !== undefined && (
                  <span className="text-xs font-medium text-green-600 bg-green-100 px-1.5 py-0.5 rounded-full">
                    {trade.distanceToTpPct.toFixed(1)}% away
                  </span>
                )}
              </div>
            </div>
          </div>

          {/* Timestamps */}
          <div className="grid grid-cols-2 gap-4">
            <div>
              <p className="text-sm text-gray-500 dark:text-gray-400">Opened At</p>
              <p className="text-sm text-gray-900 dark:text-gray-100">
                {formatDateTime(trade.openedAt)}
              </p>
            </div>
            <div>
              <p className="text-sm text-gray-500 dark:text-gray-400">Closed At</p>
              <p className="text-sm text-gray-900 dark:text-gray-100">
                {trade.closedAt ? formatDateTime(trade.closedAt) : '—'}
              </p>
            </div>
          </div>

          {/* Report IDs */}
          {(trade.technicalReportId || trade.sentimentReportId) && (
            <div className="space-y-3">
              <h3 className="text-sm font-medium text-gray-700 dark:text-gray-300">
                Linked Reports
              </h3>
              <div className="space-y-2">
                {trade.technicalReportId && (
                  <div className="flex items-center gap-2">
                    <span className="text-sm text-gray-500 dark:text-gray-400">Technical:</span>
                    <span className="text-sm font-mono text-blue-600 dark:text-blue-400">
                      {trade.technicalReportId}
                    </span>
                  </div>
                )}
                {trade.sentimentReportId && (
                  <div className="flex items-center gap-2">
                    <span className="text-sm text-gray-500 dark:text-gray-400">Sentiment:</span>
                    <span className="text-sm font-mono text-blue-600 dark:text-blue-400">
                      {trade.sentimentReportId}
                    </span>
                  </div>
                )}
              </div>
            </div>
          )}

          {/* Decision Rationale */}
          {trade.decisionRationale && (
            <div className="space-y-2">
              <h3 className="text-sm font-medium text-gray-700 dark:text-gray-300">
                Decision Rationale
              </h3>
              <p className="text-sm text-gray-600 dark:text-gray-400 bg-gray-50 dark:bg-gray-900 rounded-lg p-3">
                {trade.decisionRationale}
              </p>
            </div>
          )}

          {/* Trade Explanation */}
          <div className="border-t border-gray-200 dark:border-gray-700 pt-4">
            <TradeExplanation trade={trade} />
          </div>
        </div>
      </div>
    </div>
  );
}