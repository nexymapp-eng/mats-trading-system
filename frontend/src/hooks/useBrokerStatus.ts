'use client';

import { useEffect, useState, useCallback } from 'react';

export interface BrokerHealth {
  status: string;
  gateway_connected: boolean;
  session_valid: boolean;
  live_trading_enabled: boolean;
}

export interface BrokerPosition {
  symbol: string;
  side: string;
  quantity: number;
  avg_cost: number;
  market_value: number;
  unrealized_pnl: number;
  contract_id?: number;
}

export function useBrokerStatus(refreshMs = 15000) {
  const [health, setHealth] = useState<BrokerHealth | null>(null);
  const [positions, setPositions] = useState<BrokerPosition[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);

  const fetchAll = useCallback(async () => {
    try {
      const [healthRes, posRes] = await Promise.all([
        fetch('/api/broker/health', { cache: 'no-store' }),
        fetch('/api/broker/positions', { cache: 'no-store' }),
      ]);

      if (healthRes.ok) {
        const h = await healthRes.json();
        setHealth(h);
      } else {
        setHealth(null);
      }

      if (posRes.ok) {
        const p = await posRes.json();
        setPositions(Array.isArray(p) ? p : p.positions ?? []);
      }

      setError(null);
      setLastUpdated(new Date());
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to reach broker agent');
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchAll();
    const interval = setInterval(fetchAll, refreshMs);
    return () => clearInterval(interval);
  }, [fetchAll, refreshMs]);

  return { health, positions, isLoading, error, lastUpdated, refetch: fetchAll };
}
