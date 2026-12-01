'use client';

import { useState, useEffect } from 'react';
import { useSupabase } from '@/lib/supabase/context';
import type { Portfolio } from '@/types';
import type { RealtimeChannel } from '@supabase/supabase-js';

export function usePortfolio() {
  const supabase = useSupabase();
  const [portfolio, setPortfolio] = useState<Portfolio | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<Error | null>(null);

  useEffect(() => {
    // Initial fetch
    const fetchPortfolio = async () => {
      try {
        let { data, error: fetchError } = await supabase
          .from('portfolio')
          .select('*')
          .eq('is_active', true)
          .limit(1)
          .maybeSingle();

        if (!data) {
          const fallback = await supabase
            .from('portfolio')
            .select('*')
            .eq('name', 'default')
            .maybeSingle();
          data = fallback.data;
          fetchError = fallback.error;
        }

        if (fetchError) throw fetchError;

        // Transform snake_case to camelCase
        if (data) {
          const portData = data;
          setPortfolio({
            id: portData.id,
            balance: Number(portData.current_balance),
            initialCapital: Number(portData.initial_capital || 1000),
            dailyPnl: Number(portData.daily_pnl),
            totalPnl: Number(portData.total_pnl),
            isTradingHalted: Boolean(portData.is_trading_halted),
            haltReason: portData.halt_reason ?? null,
            isTradingPaused: Boolean(portData.is_trading_paused),
            pauseReason: portData.pause_reason ?? null,
            updatedAt: portData.updated_at,
          });
        }
      } catch (err) {
        setError(err instanceof Error ? err : new Error('Failed to fetch portfolio'));
      } finally {
        setIsLoading(false);
      }
    };

    fetchPortfolio();

    // Subscribe to real-time updates
    let channel: RealtimeChannel | undefined;
    try {
      channel = supabase
        .channel('portfolio-channel')
        .on(
          'postgres_changes',
          {
            event: 'UPDATE',
            schema: 'public',
            table: 'portfolio',
          },
          (payload) => {
            const data = payload.new as Record<string, unknown>;
            setPortfolio({
              id: data.id as string,
              balance: Number(data.current_balance),
              initialCapital: Number(data.initial_capital || 1000),
              dailyPnl: Number(data.daily_pnl),
              totalPnl: Number(data.total_pnl),
              isTradingHalted: Boolean(data.is_trading_halted),
              haltReason: (data.halt_reason as string | null) ?? null,
              isTradingPaused: Boolean(data.is_trading_paused),
              pauseReason: (data.pause_reason as string | null) ?? null,
              updatedAt: data.updated_at as string,
            });
          }
        )
        .subscribe();
    } catch (err) {
      console.error('Subscription error:', err);
    }

    return () => {
      if (channel) {
        supabase.removeChannel(channel);
      }
    };
  }, [supabase]);

  return {
    portfolio,
    isLoading,
    error,
    hasPortfolio: !!portfolio,
  };
}
