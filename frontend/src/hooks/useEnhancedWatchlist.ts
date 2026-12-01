'use client';

import { useState, useEffect } from 'react';
import { useSupabase } from '@/lib/supabase/context';
import type { EnhancedWatchlistItem } from '@/types';
import type { RealtimeChannel } from '@supabase/supabase-js';

function formatCooldownRemaining(unblocksAt: string | null): string | null {
  if (!unblocksAt) return null;
  const diffMs = new Date(unblocksAt).getTime() - Date.now();
  if (diffMs <= 0) return null;

  const totalMinutes = Math.ceil(diffMs / 60000);
  const hours = Math.floor(totalMinutes / 60);
  const minutes = totalMinutes % 60;
  return `${hours}h ${minutes}m`;
}

export function useEnhancedWatchlist() {
  const supabase = useSupabase();
  const [watchlist, setWatchlist] = useState<EnhancedWatchlistItem[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<Error | null>(null);

  useEffect(() => {
    let cancelled = false;

    const fetchWatchlist = async () => {
      try {
        const { data, error: fetchError } = await supabase
          .from('watchlist')
          .select(
            'id, symbol, priority, last_scanned_at, is_active, scan_interval_minutes, assets (id, name, asset_type, shariah_status)',
          )
          .eq('is_active', true)
          .order('priority', { ascending: false });

        if (fetchError) throw fetchError;

        if (!data || cancelled) {
          if (!cancelled) setWatchlist([]);
          return;
        }

        const symbols = data.map((w: Record<string, unknown>) => w.symbol as string);

        const [techRes, sentRes, shariahRes, cooldownRes] = await Promise.all([
          symbols.length > 0
            ? supabase
                .from('technical_reports')
                .select('symbol, direction, confidence, created_at, current_price')
                .in('symbol', symbols)
                .order('created_at', { ascending: false })
            : Promise.resolve({ data: [] }),
          symbols.length > 0
            ? supabase
                .from('sentiment_reports')
                .select('symbol, sentiment, confidence, created_at')
                .in('symbol', symbols)
                .order('created_at', { ascending: false })
            : Promise.resolve({ data: [] }),
          symbols.length > 0
            ? supabase
                .from('shariah_classifications')
                .select('symbol, status, classification_method, confidence, reason, created_at')
                .in('symbol', symbols)
                .order('created_at', { ascending: false })
            : Promise.resolve({ data: [] }),
          symbols.length > 0
            ? supabase
                .from('trade_cooldowns')
                .select('symbol, cooldown_until, cooldown_reason, updated_at')
                .in('symbol', symbols)
            : Promise.resolve({ data: [] }),
        ]);

        const techMap = new Map<string, Record<string, unknown>>();
        for (const row of techRes.data || []) {
          const sym = row.symbol as string;
          if (!techMap.has(sym)) techMap.set(sym, row as Record<string, unknown>);
        }

        const sentMap = new Map<string, Record<string, unknown>>();
        for (const row of sentRes.data || []) {
          const sym = row.symbol as string;
          if (!sentMap.has(sym)) sentMap.set(sym, row as Record<string, unknown>);
        }

        const shariahMap = new Map<string, Record<string, unknown>>();
        for (const row of shariahRes.data || []) {
          const sym = row.symbol as string;
          if (!shariahMap.has(sym)) shariahMap.set(sym, row as Record<string, unknown>);
        }

        const cooldownMap = new Map<string, Record<string, unknown>>();
        for (const row of cooldownRes.data || []) {
          cooldownMap.set(row.symbol as string, row as Record<string, unknown>);
        }

        if (cancelled) return;

        const enhanced: EnhancedWatchlistItem[] = data.map((item: Record<string, unknown>) => {
          const symbol = item.symbol as string;
          const asset = item.assets as Record<string, unknown> | null;
          const shariah = shariahMap.get(symbol) || null;
          const cooldownRow = cooldownMap.get(symbol) || null;
          const unblocksAt = (cooldownRow?.cooldown_until as string | null) || null;
          const isBlocked = Boolean(unblocksAt && new Date(unblocksAt).getTime() > Date.now());
          const techRecord = techMap.get(symbol) || null;
          const sentRecord = sentMap.get(symbol) || null;
          const currentPrice = techRecord?.current_price ? Number(techRecord.current_price) : null;

          return {
            id: item.id as string,
            symbol,
            name: (asset?.name as string) || symbol,
            assetType:
              (asset?.asset_type as EnhancedWatchlistItem['assetType']) ||
              (symbol.includes('USDT') || symbol.includes('USDC') ? 'crypto' : 'stock'),
            shariahStatus:
              (shariah?.status as 'halal' | 'haram' | 'unclassified') ||
              (asset?.shariah_status as 'halal' | 'haram' | 'unclassified') ||
              'unclassified',
            lastScannedAt: (item.last_scanned_at as string) || null,
            priority: (item.priority as number) || 0,
            scanIntervalMinutes: (item.scan_interval_minutes as number) ?? 15,
            technicalDirection: (techRecord?.direction as string) || null,
            technicalConfidence: techRecord?.confidence ? parseFloat(String(techRecord.confidence)) : null,
            sentiment: (sentRecord?.sentiment as string) || null,
            sentimentConfidence: sentRecord?.confidence ? parseFloat(String(sentRecord.confidence)) : null,
            cooldown: {
              isBlocked,
              reason: isBlocked ? (cooldownRow?.cooldown_reason as string) || 'post_trade_cooldown' : 'not_blocked',
              unblocksAt,
              remainingText: formatCooldownRemaining(unblocksAt),
            },
            shariahMethod: (shariah?.classification_method as string | null) || null,
            shariahConfidence: shariah?.confidence ? Number(shariah.confidence) : null,
            shariahReason: (shariah?.reason as string | null) || null,
            currentPrice,
            priceChangePct: null,
          };
        });

        setWatchlist(enhanced);
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err : new Error('Failed to fetch watchlist'));
        }
      } finally {
        if (!cancelled) setIsLoading(false);
      }
    };

    fetchWatchlist();

    let channel: RealtimeChannel | undefined;
    try {
      channel = supabase
        .channel('watchlist-enhanced-channel')
        .on('postgres_changes', { event: '*', schema: 'public', table: 'watchlist' }, () => {
          fetchWatchlist();
        })
        .subscribe();
    } catch (err) {
      console.error('Subscription error:', err);
    }

    return () => {
      cancelled = true;
      if (channel) {
        supabase.removeChannel(channel);
      }
    };
  }, [supabase]);

  const analyzeAsset = async (symbol: string) => {
    const encodedSymbol = encodeURIComponent(symbol);
    const resp = await fetch(`/api/mats/analyze/${encodedSymbol}`, { method: 'POST' });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    return resp.json();
  };

  return { watchlist, isLoading, error, analyzeAsset };
}
