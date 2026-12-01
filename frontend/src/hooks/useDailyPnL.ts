'use client';

import { useState, useEffect } from 'react';
import { useSupabase } from '@/lib/supabase/context';
import type { DailyPnL } from '@/types';

export function useDailyPnL() {
  const supabase = useSupabase();
  const [dailyData, setDailyData] = useState<DailyPnL[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<Error | null>(null);

  useEffect(() => {
    const fetchData = async () => {
      try {
        const { data, error: fetchError } = await supabase
          .from('trades')
          .select('closed_at, pnl')
          .eq('status', 'closed')
          .not('closed_at', 'is', null);

        if (fetchError) throw fetchError;

        // Group by date
        const grouped = new Map<string, { pnl: number; count: number }>();
        (data || []).forEach((row: Record<string, unknown>) => {
          const date = (row.closed_at as string).split('T')[0];
          const pnl = typeof row.pnl === 'number' ? row.pnl : parseFloat((row.pnl as string) || '0');
          const existing = grouped.get(date) || { pnl: 0, count: 0 };
          grouped.set(date, { pnl: existing.pnl + pnl, count: existing.count + 1 });
        });

        const result: DailyPnL[] = Array.from(grouped.entries())
          .map(([date, stats]) => ({
            date,
            pnl: stats.pnl,
            tradeCount: stats.count,
          }))
          .sort((a, b) => a.date.localeCompare(b.date));

        setDailyData(result);
      } catch (err) {
        setError(err instanceof Error ? err : new Error('Failed to fetch daily P&L'));
      } finally {
        setIsLoading(false);
      }
    };

    fetchData();
  }, [supabase]);

  return { dailyData, isLoading, error };
}
