'use client';

import { useSupabase } from '@/lib/supabase/context';
import { useState, useEffect } from 'react';
import type { TechnicalReport, SentimentReport } from '@/types';
import { Badge } from '@/components/ui/Badge';
import { Card } from '@/components/ui/Card';
import { formatCurrency } from '@/lib/utils/format';

interface TradeExplanationProps {
  trade: {
    id: string;
    symbol: string;
    entryPrice: number;
    exitPrice: number | null;
    stopLoss: number | null;
    takeProfit: number | null;
    quantity: number;
    pnl: number | null;
    decisionScore: number | null;
    decisionRationale: string | null;
    technicalReportId: string | null;
    sentimentReportId: string | null;
    shariahCheckId: string | null;
    openedAt: string;
    closedAt: string | null;
    status: string;
  };
}

export function TradeExplanation({ trade }: TradeExplanationProps) {
  const supabase = useSupabase();
  const [techReport, setTechReport] = useState<TechnicalReport | null>(null);
  const [sentimentReport, setSentimentReport] = useState<SentimentReport | null>(null);
  const [shariahStatus, setShariahStatus] = useState<string | null>(null);
  const [shariahReason, setShariahReason] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(true);

  useEffect(() => {
    const fetchData = async () => {
      setIsLoading(true);
      try {
        // Fetch technical report
        if (trade.technicalReportId) {
          const { data } = await supabase
            .from('technical_reports')
            .select('*')
            .eq('id', trade.technicalReportId)
            .single();
          if (data) {
            setTechReport({
              id: data.id,
              symbol: data.symbol,
              assetType: data.asset_type,
              timeframes: data.timeframes || [],
              rsi: data.rsi,
              macdValue: data.macd_value,
              macdSignal: data.macd_signal,
              macdHistogram: data.macd_histogram,
              bollingerUpper: data.bollinger_upper,
              bollingerMiddle: data.bollinger_middle,
              bollingerLower: data.bollinger_lower,
              ema9: data.ema_9,
              ema21: data.ema_21,
              ema50: data.ema_50,
              ema200: data.ema_200,
              atr: data.atr,
              adx: data.adx,
              stochasticRsi: data.stochastic_rsi,
              volumeTrend: data.volume_trend,
              patternsDetected: data.patterns_detected || [],
              fibonacciLevels: data.fibonacci_levels || {},
              supportLevels: data.support_levels || [],
              resistanceLevels: data.resistance_levels || [],
              aiSummary: data.ai_summary,
              direction: data.direction,
              confidence: data.confidence,
              createdAt: data.created_at,
            });
          }
        }

        // Fetch sentiment report
        if (trade.sentimentReportId) {
          const { data } = await supabase
            .from('sentiment_reports')
            .select('*')
            .eq('id', trade.sentimentReportId)
            .single();
          if (data) {
            setSentimentReport({
              id: data.id,
              symbol: data.symbol,
              newsCount: data.news_count,
              newsItemIds: data.news_item_ids || [],
              avgCredibility: data.avg_credibility,
              sentiment: data.sentiment,
              sentimentScore: data.sentiment_score,
              keyEvents: data.key_events || [],
              aiSummary: data.ai_summary,
              confidence: data.confidence,
              createdAt: data.created_at,
            });
          }
        }

        // Fetch shariah status
        if (trade.shariahCheckId) {
          const { data } = await supabase
            .from('shariah_classifications')
            .select('status, reason')
            .eq('id', trade.shariahCheckId)
            .single();
          if (data) {
            setShariahStatus(data.status);
            setShariahReason(data.reason);
          }
        }
      } catch (err) {
        console.error('Error fetching trade explanation data:', err);
      } finally {
        setIsLoading(false);
      }
    };

    fetchData();
  }, [supabase, trade.technicalReportId, trade.sentimentReportId, trade.shariahCheckId]);

  if (isLoading) {
    return (
      <div className="p-4 text-center text-gray-500 dark:text-gray-400">
        <span className="animate-pulse">Loading trade analysis...</span>
      </div>
    );
  }

  const riskAmount = trade.stopLoss
    ? Math.abs(trade.entryPrice - trade.stopLoss) * trade.quantity
    : 0;
  const rewardAmount = trade.takeProfit
    ? Math.abs(trade.takeProfit - trade.entryPrice) * trade.quantity
    : 0;
  const riskReward = riskAmount > 0 ? (rewardAmount / riskAmount).toFixed(1) : 'N/A';

  const positionValue = trade.entryPrice * trade.quantity;

  return (
    <div className="space-y-4">
      <h3 className="text-lg font-semibold text-gray-900 dark:text-gray-100">
        Why did the system open this trade?
      </h3>

      {/* Shariah */}
      <div className="flex items-start gap-3">
        <span className="text-green-500 mt-0.5">✅</span>
        <div>
          <p className="text-sm font-medium text-gray-900 dark:text-gray-100">
            Shariah: {trade.symbol} is classified{' '}
            <Badge variant={shariahStatus === 'halal' ? 'success' : 'warning'} size="sm">
              {shariahStatus?.toUpperCase() || 'UNKNOWN'}
            </Badge>
          </p>
          {shariahReason && (
            <p className="text-xs text-gray-500 dark:text-gray-400 mt-0.5">
              {shariahReason}
            </p>
          )}
        </div>
      </div>

      {/* Technical */}
      <div className="flex items-start gap-3">
        <span className="text-blue-500 mt-0.5">📊</span>
        <div>
          <p className="text-sm font-medium text-gray-900 dark:text-gray-100">Technical:</p>
          {techReport ? (
            <div className="text-xs text-gray-600 dark:text-gray-400 space-y-1 mt-1">
              <p>
                RSI={techReport.rsi ?? 'N/A'} ({getRsiInterpretation(techReport.rsi)}),{' '}
                MACD {getMacdInterpretation(techReport.macdValue, techReport.macdSignal)},{' '}
                Price above EMA21, ADX={techReport.adx ?? 'N/A'} ({getAdxInterpretation(techReport.adx)})
              </p>
              {techReport.patternsDetected && techReport.patternsDetected.length > 0 && (
                <p>Patterns: {techReport.patternsDetected.join(', ')}</p>
              )}
              <p className="text-blue-600 dark:text-blue-400">
                Direction: {techReport.direction} ({techReport.confidence ?? 0}% confidence)
              </p>
            </div>
          ) : (
            <p className="text-xs text-gray-500 dark:text-gray-400">No technical report available</p>
          )}
        </div>
      </div>

      {/* Sentiment */}
      <div className="flex items-start gap-3">
        <span className="text-purple-500 mt-0.5">📰</span>
        <div>
          <p className="text-sm font-medium text-gray-900 dark:text-gray-100">Sentiment:</p>
          {sentimentReport ? (
            <div className="text-xs text-gray-600 dark:text-gray-400 space-y-1 mt-1">
              <p>
                {sentimentReport.newsCount} articles analyzed —{' '}
                {sentimentReport.sentimentScore ? `${sentimentReport.sentimentScore}%` : 'N/A'} {sentimentReport.sentiment} tone
              </p>
              {sentimentReport.keyEvents && sentimentReport.keyEvents.length > 0 && (
                <p className="italic">
                  Top story: &ldquo;{sentimentReport.keyEvents[0]}&rdquo;
                </p>
              )}
            </div>
          ) : (
            <p className="text-xs text-gray-500 dark:text-gray-400">No sentiment report available</p>
          )}
        </div>
      </div>

      {/* Combined Score & Risk */}
      <Card className="p-3 bg-gray-50 dark:bg-gray-900/50 border-gray-200 dark:border-gray-700">
        <div className="grid grid-cols-2 gap-3 text-xs">
          <div>
            <span className="text-gray-500 dark:text-gray-400">Combined Score:</span>
            <p className="font-semibold text-gray-900 dark:text-gray-100">
              {trade.decisionScore ?? 'N/A'}/100
              {trade.decisionScore && trade.decisionScore >= 75 && (
                <span className="text-green-600 dark:text-green-400 ml-1">(threshold: 75)</span>
              )}
            </p>
          </div>
          <div>
            <span className="text-gray-500 dark:text-gray-400">Risk:Reward:</span>
            <p className="font-semibold text-gray-900 dark:text-gray-100">1:{riskReward}</p>
          </div>
          <div>
            <span className="text-gray-500 dark:text-gray-400">Risked:</span>
            <p className="font-semibold text-gray-900 dark:text-gray-100">{formatCurrency(riskAmount)}</p>
          </div>
          <div>
            <span className="text-gray-500 dark:text-gray-400">Targeted:</span>
            <p className="font-semibold text-gray-900 dark:text-gray-100">{formatCurrency(rewardAmount)}</p>
          </div>
          <div className="col-span-2">
            <span className="text-gray-500 dark:text-gray-400">Capital allocated:</span>
            <p className="font-semibold text-gray-900 dark:text-gray-100">
              {formatCurrency(positionValue)}
            </p>
          </div>
        </div>
      </Card>

      {/* What went wrong (for closed losing trades) */}
      {trade.status === 'closed' && (trade.pnl || 0) < 0 && trade.stopLoss && (
        <div className="flex items-start gap-3 p-3 bg-red-50 dark:bg-red-900/20 rounded-lg border border-red-200 dark:border-red-800">
          <span className="text-red-500 mt-0.5">⚠️</span>
          <div>
            <p className="text-sm font-medium text-red-800 dark:text-red-200">What went wrong:</p>
            <p className="text-xs text-red-700 dark:text-red-300 mt-1">
              Stop loss at {formatCurrency(trade.stopLoss)} was hit when {trade.symbol} dropped from{' '}
              {formatCurrency(trade.entryPrice)} to {formatCurrency(trade.exitPrice || trade.stopLoss)}.
              Loss: {formatCurrency(trade.pnl || 0)}
            </p>
          </div>
        </div>
      )}
    </div>
  );
}

function getRsiInterpretation(rsi: number | null): string {
  if (rsi === null) return 'neutral';
  if (rsi > 70) return 'overbought';
  if (rsi > 55) return 'neutral-bullish';
  if (rsi > 45) return 'neutral';
  if (rsi > 30) return 'neutral-bearish';
  return 'oversold';
}

function getMacdInterpretation(macd: number | null, signal: number | null): string {
  if (macd === null || signal === null) return 'N/A';
  if (macd > signal) return 'positive crossover';
  if (macd < signal) return 'negative crossover';
  return 'neutral';
}

function getAdxInterpretation(adx: number | null): string {
  if (adx === null) return 'N/A';
  if (adx > 50) return 'very strong trend';
  if (adx > 25) return 'strong trend';
  if (adx > 20) return 'trend emerging';
  return 'weak/no trend';
}
