'use client';

import { useState, useEffect } from 'react';
import { useSupabase } from '@/lib/supabase/context';
import type { Trade } from '@/types';
import type { RealtimeChannel } from '@supabase/supabase-js';
import { buildTrade, applyLivePrice } from '@/lib/utils/tradeMapper';

type Supa = ReturnType<typeof useSupabase>;

async function fetchTradeRelations(
  supabase: Supa,
  symbols: string[],
  tradeIds: string[],
  riskAssessmentIds: string[],
  smartExitSignalIds: string[],
): Promise<{
  tech: Record<string, Record<string, unknown>>;
  sent: Record<string, Record<string, unknown>>;
  shariah: Record<string, Record<string, unknown>>;
  partials: Record<string, Record<string, unknown>[]>;
  risk: Record<string, Record<string, unknown>>;
  smartExit: Record<string, Record<string, unknown>>;
  mods: Record<string, Record<string, unknown>[]>;
}> {
  const tech: Record<string, Record<string, unknown>> = {};
  const sent: Record<string, Record<string, unknown>> = {};
  const shariah: Record<string, Record<string, unknown>> = {};
  const partials: Record<string, Record<string, unknown>[]> = {};
  const risk: Record<string, Record<string, unknown>> = {};
  const smartExit: Record<string, Record<string, unknown>> = {};
  const mods: Record<string, Record<string, unknown>[]> = {};

  if (symbols.length === 0 && tradeIds.length === 0 && riskAssessmentIds.length === 0 && smartExitSignalIds.length === 0) {
    return { tech, sent, shariah, partials, risk, smartExit, mods };
  }

  const queries: PromiseLike<unknown>[] = [];

  if (symbols.length > 0) {
    queries.push(
      supabase
        .from('technical_reports')
        .select('symbol,rsi,adx,macd_histogram,direction,confidence,pattern_score,trend_strength,current_price,created_at')
        .in('symbol', symbols)
        .order('created_at', { ascending: false })
        .then((r) => {
          for (const row of r.data || []) {
            const sym = row.symbol as string;
            if (!tech[sym]) tech[sym] = row as Record<string, unknown>;
          }
        }),
      supabase
        .from('sentiment_reports')
        .select('symbol,sentiment,sentiment_score,confidence,news_count,avg_credibility,created_at')
        .in('symbol', symbols)
        .order('created_at', { ascending: false })
        .then((r) => {
          for (const row of r.data || []) {
            const sym = row.symbol as string;
            if (!sent[sym]) sent[sym] = row as Record<string, unknown>;
          }
        }),
      supabase
        .from('shariah_classifications')
        .select('symbol,status,classification_method,confidence,reason,created_at')
        .in('symbol', symbols)
        .order('created_at', { ascending: false })
        .then((r) => {
          for (const row of r.data || []) {
            const sym = row.symbol as string;
            if (!shariah[sym]) shariah[sym] = row as Record<string, unknown>;
          }
        }),
    );
  }

  if (tradeIds.length > 0) {
    queries.push(
      supabase
        .from('trade_partial_closes')
        .select('id,trade_id,close_type,quantity,close_price,pnl,pnl_pct,notes,closed_at')
        .in('trade_id', tradeIds)
        .order('closed_at', { ascending: false })
        .then((r) => {
          for (const row of r.data || []) {
            const tid = row.trade_id as string;
            if (!partials[tid]) partials[tid] = [];
            partials[tid].push(row as Record<string, unknown>);
          }
        }),
      supabase
        .from('trade_modifications')
        .select('id,trade_id,field_modified,old_value,new_value,rationale,modified_at')
        .in('trade_id', tradeIds)
        .order('modified_at', { ascending: false })
        .then((r) => {
          for (const row of r.data || []) {
            const tid = row.trade_id as string;
            if (!mods[tid]) mods[tid] = [];
            mods[tid].push(row as Record<string, unknown>);
          }
        }),
    );
  }

  if (riskAssessmentIds.length > 0) {
    queries.push(
      supabase
        .from('risk_assessments')
        .select('*')
        .in('id', riskAssessmentIds)
        .then((r) => {
          for (const row of r.data || []) {
            risk[row.id as string] = row as Record<string, unknown>;
          }
        }),
    );
  }

  if (smartExitSignalIds.length > 0) {
    queries.push(
      supabase
        .from('smart_exit_signals')
        .select('*')
        .in('id', smartExitSignalIds)
        .then((r) => {
          for (const row of r.data || []) {
            smartExit[row.id as string] = row as Record<string, unknown>;
          }
        }),
    );
  }

  await Promise.all(queries.map((p) => Promise.resolve(p).catch(() => undefined)));
  return { tech, sent, shariah, partials, risk, smartExit, mods };
}

function mergeRelations(
  items: Record<string, unknown>[],
  relations: Awaited<ReturnType<typeof fetchTradeRelations>>,
): Record<string, unknown>[] {
  return items.map((item) => {
    const riskAssessmentId = item.risk_assessment_id as string | null;
    const smartExitSignalId = item.smart_exit_signal_id as string | null;
    const id = item.id as string;
    return {
      ...item,
      risk_assessments: riskAssessmentId ? relations.risk[riskAssessmentId] ?? null : null,
      smart_exit_signals: smartExitSignalId ? relations.smartExit[smartExitSignalId] ?? null : null,
      trade_modifications: relations.mods[id] || [],
      technical_reports: relations.tech[item.symbol as string] || null,
      sentiment_reports: relations.sent[item.symbol as string] || null,
      shariah_classifications: relations.shariah[item.symbol as string] || null,
      trade_partial_closes: relations.partials[id] || [],
    };
  });
}

function buildTradesFromRows(merged: Record<string, unknown>[]): Trade[] {
  return merged.map((item) => {
    const risk = Array.isArray(item.risk_assessments)
      ? item.risk_assessments[0]
      : item.risk_assessments;
    const riskScore =
      risk && typeof risk === 'object' && 'risk_score' in risk
        ? Number((risk as Record<string, unknown>).risk_score)
        : null;
    return buildTrade(item, riskScore);
  });
}

export function useRealtimeTrades() {
  const supabase = useSupabase();
  const [trades, setTrades] = useState<Trade[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<Error | null>(null);

  useEffect(() => {
    let cancelled = false;

    const fetchTrades = async () => {
      try {
        const { data, error: fetchError } = await supabase
          .from('trades')
          .select('*')
          .order('opened_at', { ascending: false })
          .limit(120);

        if (fetchError) throw fetchError;

        if (data && !cancelled) {
          const symbols = Array.from(new Set(data.map((t: Record<string, unknown>) => t.symbol as string).filter(Boolean)));
          const tradeIds = data.map((t: Record<string, unknown>) => t.id as string);
          const riskAssessmentIds = data
            .map((t: Record<string, unknown>) => t.risk_assessment_id as string | null)
            .filter((id): id is string => Boolean(id));
          const smartExitSignalIds = data
            .map((t: Record<string, unknown>) => t.smart_exit_signal_id as string | null)
            .filter((id): id is string => Boolean(id));

          const relations = await fetchTradeRelations(supabase, symbols, tradeIds, riskAssessmentIds, smartExitSignalIds);

          if (cancelled) return;

          const merged = mergeRelations(data as Record<string, unknown>[], relations);
          setTrades(buildTradesFromRows(merged));
        }
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err : new Error('Failed to fetch trades'));
        }
      } finally {
        if (!cancelled) setIsLoading(false);
      }
    };

    fetchTrades();

    let channel: RealtimeChannel | undefined;
    try {
      channel = supabase
        .channel('trades-channel')
        .on(
          'postgres_changes',
          { event: '*', schema: 'public', table: 'trades' },
          (payload) => {
            if (payload.eventType !== 'INSERT' && payload.eventType !== 'UPDATE') return;
            const data = payload.new as Record<string, unknown>;
            void (async () => {
              try {
                const symbols = data.symbol ? [data.symbol as string] : [];
                const tradeIds = [data.id as string];
                const riskAssessmentIds = data.risk_assessment_id ? [data.risk_assessment_id as string] : [];
                const smartExitSignalIds = data.smart_exit_signal_id ? [data.smart_exit_signal_id as string] : [];
                const relations = await fetchTradeRelations(supabase, symbols, tradeIds, riskAssessmentIds, smartExitSignalIds);
                const [merged] = mergeRelations([data], relations);
                const trade = buildTradesFromRows([merged])[0];

                setTrades((prev) => {
                  if (payload.eventType === 'INSERT') {
                    return [trade, ...prev.filter((t) => t.id !== trade.id)].slice(0, 120);
                  }
                  return prev.map((t) => (t.id === trade.id ? trade : t));
                });
              } catch {
                // silent — next poll will recover
              }
            })();
          },
        )
        .subscribe();
    } catch (err) {
      console.error('Subscription error:', err);
    }

    const pollPrices = async () => {
      try {
        const response = await fetch('/api/mats/trades/prices', { cache: 'no-store' });
        if (!response.ok) return;

        const payload = await response.json();
        const pricePayload = payload.data ?? payload;
        if (!pricePayload?.prices?.length) return;

        setTrades((prevTrades) => {
          const priceMap = new Map(
            pricePayload.prices.map((p: Record<string, unknown>) => [p.trade_id, p]),
          );
          return prevTrades.map((trade) => {
            if (trade.status === 'open' && priceMap.has(trade.id)) {
              return applyLivePrice(trade, priceMap.get(trade.id) as Record<string, unknown>);
            }
            return trade;
          });
        });
      } catch (err) {
        console.error('Failed to poll prices', err);
      }
    };

    let intervalId: ReturnType<typeof setInterval> | null = null;
    const startPolling = () => {
      if (intervalId) return;
      intervalId = setInterval(pollPrices, 30000);
    };
    const stopPolling = () => {
      if (intervalId) {
        clearInterval(intervalId);
        intervalId = null;
      }
    };
    const handleVisibilityChange = () => {
      if (document.hidden) {
        stopPolling();
      } else {
        void pollPrices();
        startPolling();
      }
    };

    document.addEventListener('visibilitychange', handleVisibilityChange);
    startPolling();

    return () => {
      cancelled = true;
      stopPolling();
      document.removeEventListener('visibilitychange', handleVisibilityChange);
      if (channel) {
        supabase.removeChannel(channel);
      }
    };
  }, [supabase]);

  return {
    trades,
    isLoading,
    error,
    hasTrades: trades.length > 0,
  };
}
