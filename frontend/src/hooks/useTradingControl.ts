'use client';

import { useState, useCallback } from 'react';
import { usePortfolio } from './usePortfolio';

export function useTradingControl() {
  const { portfolio } = usePortfolio();
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<Error | null>(null);

  const apiCall = useCallback(async (endpoint: string) => {
    const resp = await fetch(`/api/mats${endpoint}`, {
      method: 'POST',
    });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    return resp.json();
  }, []);

  const pauseTrading = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      await apiCall('/trading/pause');
    } catch (err) {
      setError(err instanceof Error ? err : new Error('Pause failed'));
      throw err;
    } finally {
      setIsLoading(false);
    }
  }, [apiCall]);

  const resumeTrading = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      await apiCall('/trading/resume');
    } catch (err) {
      setError(err instanceof Error ? err : new Error('Resume failed'));
      throw err;
    } finally {
      setIsLoading(false);
    }
  }, [apiCall]);

  return {
    isPaused: portfolio?.isTradingPaused ?? false,
    pauseReason: portfolio?.pauseReason ?? null,
    isLoading,
    error,
    pauseTrading,
    resumeTrading,
  };
}
