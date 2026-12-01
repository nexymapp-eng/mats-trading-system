'use client';

import { useState, useEffect, useCallback } from 'react';
import type { StatusSummary } from '@/types';

export function useStatusSummary() {
  const [status, setStatus] = useState<StatusSummary | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<Error | null>(null);

  const fetchStatus = useCallback(async () => {
    try {
      const resp = await fetch('/api/mats/status/summary', { cache: 'no-store' });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const envelope = await resp.json();
      if (!envelope.success) throw new Error(envelope.error?.message || 'Failed');
      const data = envelope.data;
      setStatus({
        allHealthy: data.all_healthy,
        circuitBreakerActive: data.circuit_breaker_active,
        lastScanTime: data.last_scan_seconds_ago,
        nextScanSeconds: data.next_scan_seconds,
        capitalDeployed: data.capital_deployed,
        capitalLimit: data.capital_limit,
        capitalAvailable: data.capital_available,
        capitalPct: data.capital_pct,
        openPositions: data.open_positions,
        portfolioBalance: data.portfolio_balance,
        gemmaCallsToday: data.gemma_calls_today,
        gemmaLimit: data.gemma_limit,
        tradesToday: data.trades_today,
        pnlToday: data.pnl_today,
      });
    } catch (err) {
      setError(err instanceof Error ? err : new Error('Failed to fetch status'));
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchStatus();
    const interval = setInterval(fetchStatus, 30000); // refresh every 30s
    return () => clearInterval(interval);
  }, [fetchStatus]);

  return { status, isLoading, error, refetch: fetchStatus };
}
