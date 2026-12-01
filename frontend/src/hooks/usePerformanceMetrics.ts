'use client';

import { useState, useMemo, useEffect } from 'react';
import { useSupabase } from '@/lib/supabase/context';
import type { PerformanceMetrics, TimeRange, Trade } from '@/types';

export function usePerformanceMetrics() {
  const supabase = useSupabase();
  const [trades, setTrades] = useState<Trade[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<Error | null>(null);
  const [selectedTimeRange, setSelectedTimeRange] = useState<TimeRange>('30d');

  // Fetch trades
  useEffect(() => {
    setIsLoading(true);
    supabase
      .from('trades')
      .select('*')
      .eq('status', 'closed')
      .order('closed_at', { ascending: false })
      .then(({ data, error: fetchError }) => {
        if (fetchError) {
          setError(fetchError);
        } else if (data) {
          setTrades(
            data.map((item: Record<string, unknown>) => ({
              id: item.id as string,
              symbol: item.symbol as string,
              side: item.direction === 'buy' ? 'long' : 'short',
              entryPrice: item.entry_price as number,
              exitPrice: item.exit_price as number | null,
              quantity: item.quantity as number,
              stopLoss: item.stop_loss as number | null,
              takeProfit: item.take_profit as number | null,
              pnl: item.pnl as number,
              pnlPct: item.pnl_pct != null
                ? Number(item.pnl_pct)
                : (item.entry_price && item.quantity && Number(item.entry_price) * Number(item.quantity) > 0
                  ? (Number(item.pnl) / (Number(item.entry_price) * Number(item.quantity))) * 100
                  : null),
              outcome: (item.pnl as number) > 0 ? 'win' : (item.pnl as number) < 0 ? 'loss' : null,
              technicalReportId: item.technical_report_id as string | null,
              sentimentReportId: item.sentiment_report_id as string | null,
              shariahCheckId: item.shariah_check_id as string | null,
              decisionScore: item.decision_score as number | null,
              decisionRationale: item.decision_rationale as string | null,
              status: item.status as string,
              openedAt: item.opened_at as string,
              closedAt: item.closed_at as string | null,
            }))
          );
        }
        setIsLoading(false);
      });
  }, [supabase]);

  // Filter trades by time range
  const filteredTrades = useMemo(() => {
    if (selectedTimeRange === 'all-time') {
      return trades;
    }

    const now = new Date();
    let startDate: Date;

    switch (selectedTimeRange) {
      case '7d':
        startDate = new Date(now.getTime() - 7 * 24 * 60 * 60 * 1000);
        break;
      case '30d':
        startDate = new Date(now.getTime() - 30 * 24 * 60 * 60 * 1000);
        break;
      default:
        return trades;
    }

    return trades.filter((trade) => {
      const closedAt = trade.closedAt ? new Date(trade.closedAt) : new Date();
      return closedAt >= startDate;
    });
  }, [trades, selectedTimeRange]);

  // Compute metrics from filtered trades
  const metrics: PerformanceMetrics = useMemo(() => {
    const totalTrades = filteredTrades.length;
    const winCount = filteredTrades.filter((t) => t.outcome === 'win').length;
    const lossCount = filteredTrades.filter((t) => t.outcome === 'loss').length;
    const winRate = totalTrades > 0 ? (winCount / totalTrades) * 100 : 0;
    const totalPnl = filteredTrades.reduce((sum, t) => sum + t.pnl, 0);

    // Calculate Sharpe Ratio based on percentage returns (pnl_pct), matching backend metrics.py
    const returns = filteredTrades
      .map((t) => (t.pnlPct != null ? t.pnlPct : (t.entryPrice && t.quantity ? (t.pnl / (t.entryPrice * t.quantity)) * 100 : 0)))
      .filter((pct) => pct !== 0 && !isNaN(pct));

    const avgReturn =
      returns.length > 0 ? returns.reduce((a, b) => a + b, 0) / returns.length : 0;
    const variance =
      returns.length > 1
        ? returns.reduce((sum, r) => sum + Math.pow(r - avgReturn, 2), 0) /
          (returns.length - 1)
        : 0;
    const stdDev = Math.sqrt(variance);
    const sharpeRatio = stdDev > 0 ? avgReturn / stdDev : 0;

    // Calculate Max Drawdown from running peak of cumulative equity curve
    const chronologicalTrades = filteredTrades
      .slice()
      .sort((a, b) => new Date(a.closedAt || a.openedAt).getTime() - new Date(b.closedAt || b.openedAt).getTime());

    let runningPeak = 0;
    let cumulativeReturn = 0;
    let maxDrawdown = 0;

    for (const trade of chronologicalTrades) {
      const retPct = trade.pnlPct != null
        ? trade.pnlPct
        : (trade.entryPrice && trade.quantity ? (trade.pnl / (trade.entryPrice * trade.quantity)) * 100 : 0);

      cumulativeReturn += retPct;
      if (cumulativeReturn > runningPeak) {
        runningPeak = cumulativeReturn;
      }
      const currentDrawdown = runningPeak - cumulativeReturn;
      if (currentDrawdown > maxDrawdown) {
        maxDrawdown = currentDrawdown;
      }
    }

    // Determine period
    const periodStart =
      filteredTrades.length > 0
        ? filteredTrades[filteredTrades.length - 1].closedAt || new Date().toISOString()
        : new Date().toISOString();
    const periodEnd =
      filteredTrades.length > 0
        ? filteredTrades[0].closedAt || new Date().toISOString()
        : new Date().toISOString();

    return {
      totalTrades,
      winCount,
      lossCount,
      winRate,
      totalPnl,
      sharpeRatio,
      maxDrawdown,
      periodStart,
      periodEnd,
    };
  }, [filteredTrades]);

  // Get PnL data for chart
  const pnlData = useMemo(() => {
    let cumulative = 0;
    return filteredTrades
      .slice()
      .reverse() // oldest first
      .map((trade) => {
        cumulative += trade.pnl;
        return {
          date: trade.closedAt
            ? new Date(trade.closedAt).toLocaleDateString()
            : '',
          pnl: trade.pnl,
          cumulative: cumulative,
        };
      });
  }, [filteredTrades]);

  // Get drawdown data for chart
  const drawdownData = useMemo(() => {
    let cumulative = 0;
    let peak = 0;
    return filteredTrades
      .slice()
      .reverse()
      .map((trade) => {
        cumulative += trade.pnl;
        if (cumulative > peak) peak = cumulative;
        const drawdown = peak > 0 ? ((peak - cumulative) / peak) * 100 : 0;
        return {
          date: trade.closedAt
            ? new Date(trade.closedAt).toLocaleDateString()
            : '',
          drawdown: drawdown,
        };
      });
  }, [filteredTrades]);

  // Win/Loss count for pie chart
  const winLossData = useMemo(() => {
    return [
      { name: 'Wins', value: metrics.winCount, color: '#22c55e' },
      { name: 'Losses', value: metrics.lossCount, color: '#ef4444' },
    ];
  }, [metrics]);

  return {
    metrics,
    pnlData,
    drawdownData,
    winLossData,
    selectedTimeRange,
    setSelectedTimeRange,
    isLoading,
    error,
  };
}