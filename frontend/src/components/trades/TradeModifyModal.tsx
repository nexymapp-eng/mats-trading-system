'use client';

import { useState, FormEvent, useEffect } from 'react';
import type { Trade } from '@/types';
import { Badge } from '@/components/ui/Badge';
import { formatCurrency } from '@/lib/utils/format';

interface TradeModifyModalProps {
  trade: Trade | null;
  onClose: () => void;
  onModify: (
    tradeId: string,
    stopLoss: string,
    takeProfit: string,
    rationale: string,
    expectedVersion: number | null | undefined
  ) => Promise<void>;
}

export function TradeModifyModal({ trade, onClose, onModify }: TradeModifyModalProps) {
  const [stopLoss, setStopLoss] = useState(trade?.stopLoss?.toString() || '');
  const [takeProfit, setTakeProfit] = useState(trade?.takeProfit?.toString() || '');
  const [rationale, setRationale] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [livePrice, setLivePrice] = useState<number | null>(trade?.currentPrice || null);

  useEffect(() => {
    if (!trade) return;
    
    // Update fields if trade changes
    setStopLoss(trade.stopLoss?.toString() || '');
    setTakeProfit(trade.takeProfit?.toString() || '');
    setLivePrice(trade.currentPrice || null);

    const fetchPrice = async () => {
      try {
        const res = await fetch('/api/mats/trades/prices', { cache: 'no-store' });
        if (res.ok) {
          const payload = await res.json();
          const pricePayload = payload.data ?? payload;
          const priceInfo = pricePayload.prices?.find(
            (item: { trade_id: string; current_price?: number | null }) =>
              item.trade_id === trade.id
          );

          if (priceInfo?.current_price != null) {
            setLivePrice(priceInfo.current_price);
          }
        }
      } catch (err) {
        console.error('Failed to fetch live price', err);
      }
    };
    fetchPrice();
  }, [trade]);

  if (!trade) return null;

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    
    if (!rationale.trim()) {
      setError('Operator rationale is required.');
      return;
    }

    if (!stopLoss.trim() && !takeProfit.trim()) {
      setError('At least one of Stop Loss or Take Profit must be provided.');
      return;
    }

    // Client-side validation
    const sl = parseFloat(stopLoss);
    const tp = parseFloat(takeProfit);
    const entry = trade.entryPrice;

    if (!isNaN(sl) && stopLoss.trim() !== '') {
      if (sl <= 0) {
        setError('Stop Loss must be greater than 0.');
        return;
      }
      if (trade.side === 'long' && sl >= entry) {
        setError(`For LONG trades, Stop Loss (${sl}) must be less than Entry Price (${entry}).`);
        return;
      }
      if (trade.side === 'short' && sl <= entry) {
        setError(`For SHORT trades, Stop Loss (${sl}) must be greater than Entry Price (${entry}).`);
        return;
      }
    }

    if (!isNaN(tp) && takeProfit.trim() !== '') {
      if (trade.side === 'long' && tp <= entry) {
        setError(`For LONG trades, Take Profit (${tp}) must be greater than Entry Price (${entry}).`);
        return;
      }
      if (trade.side === 'short' && tp >= entry) {
        setError(`For SHORT trades, Take Profit (${tp}) must be less than Entry Price (${entry}).`);
        return;
      }
    }

    try {
      setIsSubmitting(true);
      await onModify(trade.id, stopLoss, takeProfit, rationale, trade.version);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to modify trade from API.');
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 backdrop-blur-sm">
      <div className="w-full max-w-lg bg-white dark:bg-gray-800 rounded-xl shadow-2xl overflow-hidden">
        <div className="px-6 py-4 border-b border-gray-200 dark:border-gray-700 flex justify-between items-center bg-gray-50 dark:bg-gray-900/50">
          <div className="flex items-center gap-3">
            <h2 className="text-xl font-bold text-gray-900 dark:text-gray-100">
              Modify Trade: {trade.symbol}
            </h2>
            <Badge variant={trade.side === 'long' ? 'success' : 'danger'}>
              {trade.side?.toUpperCase() || 'UNKNOWN'}
            </Badge>
          </div>
          <button
            onClick={onClose}
            className="text-gray-400 hover:text-gray-600 dark:hover:text-gray-200 transition-colors"
          >
            <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>

        <form onSubmit={handleSubmit} className="p-6 space-y-4">
          {error && (
            <div className="p-3 text-sm text-red-600 bg-red-50 dark:bg-red-900/20 dark:text-red-400 rounded-lg">
              {error}
            </div>
          )}

          <div className="bg-gray-50 dark:bg-gray-900 rounded-lg p-4 grid grid-cols-2 gap-4 text-sm">
            <div>
              <p className="text-gray-500 dark:text-gray-400">Entry Price</p>
              <p className="font-semibold text-gray-900 dark:text-gray-100">{formatCurrency(trade.entryPrice)}</p>
            </div>
            <div>
              <p className="text-gray-500 dark:text-gray-400">Current Price</p>
              <p className="font-semibold text-gray-900 dark:text-gray-100">
                {livePrice ? formatCurrency(livePrice) : '—'}
              </p>
            </div>
          </div>

          <div>
            <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">
              Stop Loss (Optional)
            </label>
            <input
              type="number"
              step="any"
              value={stopLoss}
              onChange={(e) => setStopLoss(e.target.value)}
              className="w-full px-3 py-2 border border-gray-300 dark:border-gray-600 rounded-lg bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100 focus:ring-2 focus:ring-blue-500"
              placeholder={trade.stopLoss?.toString() || '0.00'}
            />
          </div>

          <div>
            <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">
              Take Profit (Optional)
            </label>
            <input
              type="number"
              step="any"
              value={takeProfit}
              onChange={(e) => setTakeProfit(e.target.value)}
              className="w-full px-3 py-2 border border-gray-300 dark:border-gray-600 rounded-lg bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100 focus:ring-2 focus:ring-blue-500"
              placeholder={trade.takeProfit?.toString() || '0.00'}
            />
          </div>

          <div>
            <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">
              Operator Rationale <span className="text-red-500">*</span>
            </label>
            <textarea
              required
              value={rationale}
              onChange={(e) => setRationale(e.target.value)}
              className="w-full px-3 py-2 border border-gray-300 dark:border-gray-600 rounded-lg bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100 focus:ring-2 focus:ring-blue-500"
              placeholder="Explain why you are modifying this trade..."
              rows={3}
            />
          </div>

          <div className="pt-4 flex justify-end gap-3 border-t border-gray-200 dark:border-gray-700">
            <button
              type="button"
              onClick={onClose}
              className="px-4 py-2 text-sm font-medium text-gray-700 bg-white border border-gray-300 rounded-lg hover:bg-gray-50 dark:bg-gray-800 dark:text-gray-300 dark:border-gray-600 dark:hover:bg-gray-700"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={isSubmitting}
              className="px-4 py-2 text-sm font-medium text-white bg-blue-600 border border-transparent rounded-lg hover:bg-blue-700 disabled:opacity-50 disabled:cursor-not-allowed flex items-center gap-2"
            >
              {isSubmitting ? 'Modifying...' : 'Modify Trade'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
