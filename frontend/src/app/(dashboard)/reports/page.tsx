'use client';

import { useEffect, useMemo, useState, useCallback } from 'react';
import { Sidebar } from '@/components/layout/Sidebar';
import { Header } from '@/components/layout/Header';
import { useSupabase } from '@/lib/supabase/context';
import { LoadingSpinner } from '@/components/ui/LoadingSpinner';
import { EmptyState } from '@/components/ui/EmptyState';
import type { TechnicalReport, SentimentReport, TopNewsItem, SourceBreakdownTier } from '@/types';
import { formatCurrency, formatRelativeTime } from '@/lib/utils/format';

type TabKey = 'technical' | 'sentiment' | 'paired';

/* ------------------------------------------------------------------ */
/*  Helpers                                                           */
/* ------------------------------------------------------------------ */

function snakeToCamel<T>(obj: Record<string, unknown>): T {
  const result: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(obj)) {
    const camel = key.replace(/_([a-z0-9])/gi, (_, letter) => letter.toUpperCase());
    result[camel] = value;
  }
  return result as T;
}

function formatPrice(value: number | undefined | null): string {
  if (value === undefined || value === null) return '—';
  if (value >= 1) return formatCurrency(value);
  return `$${value.toFixed(6)}`;
}
interface PatternSummaryItem {
  name: string;
  signal: 'bullish' | 'bearish' | 'neutral';
  desc: string;
}

function parsePatternSummary(summary: string | null | undefined): PatternSummaryItem[] {
  if (!summary) return [];
  try {
    return JSON.parse(summary) as PatternSummaryItem[];
  } catch {
    return [];
  }
}

/* ------------------------------------------------------------------ */
/*  Badge / Dot Components                                            */
/* ------------------------------------------------------------------ */

function DirectionBadge({ direction }: { direction: string | null | undefined }) {
  const base = 'px-2 py-0.5 rounded text-xs font-medium';
  if (direction === 'bullish') return <span className={`${base} bg-green-100 text-green-700 dark:bg-green-900 dark:text-green-300`}>Bullish</span>;
  if (direction === 'bearish') return <span className={`${base} bg-red-100 text-red-700 dark:bg-red-900 dark:text-red-300`}>Bearish</span>;
  return <span className={`${base} bg-gray-100 text-gray-600 dark:bg-gray-700 dark:text-gray-300`}>Neutral</span>;
}

function SentimentBadge({ sentiment }: { sentiment: string | null | undefined }) {
  const base = 'px-2 py-0.5 rounded text-xs font-medium';
  const s = sentiment ?? 'neutral';
  if (s === 'very_bullish' || s === 'bullish') return <span className={`${base} bg-green-100 text-green-700 dark:bg-green-900 dark:text-green-300`}>{s.replace('_', ' ')}</span>;
  if (s === 'very_bearish' || s === 'bearish') return <span className={`${base} bg-red-100 text-red-700 dark:bg-red-900 dark:text-red-300`}>{s.replace('_', ' ')}</span>;
  return <span className={`${base} bg-gray-100 text-gray-600 dark:bg-gray-700 dark:text-gray-300`}>Neutral</span>;
}

function SignalDot({ signal }: { signal: string }) {
  const map: Record<string, string> = {
    bullish: 'bg-green-500',
    bearish: 'bg-red-500',
    high: 'bg-green-500',
    low: 'bg-red-500',
    normal: 'bg-gray-400',
    neutral: 'bg-gray-400',
    unknown: 'bg-gray-300',
  };
  return <span className={`inline-block w-2 h-2 rounded-full mr-1.5 ${map[signal] || map.neutral}`} />;
}

function TierBadge({ tier }: { tier: number }) {
  const labels: Record<number, string> = { 1: 'Tier 1', 2: 'Tier 2', 3: 'Tier 3' };
  const colors: Record<number, string> = {
    1: 'bg-yellow-100 text-yellow-800 dark:bg-yellow-900 dark:text-yellow-300',
    2: 'bg-gray-200 text-gray-700 dark:bg-gray-600 dark:text-gray-200',
    3: 'bg-orange-100 text-orange-800 dark:bg-orange-900 dark:text-orange-300',
  };
  return <span className={`px-1.5 py-0.5 rounded text-[10px] font-medium ${colors[tier] || colors[3]}`}>{labels[tier] || 'Tier 3'}</span>;
}

function TierIcon({ tier }: { tier: string }) {
  // tier string like "Tier 1 (Reuters/FT)"
  const num = parseInt(tier.split(' ')[1], 10);
  const stars: Record<number, string> = { 1: '🥇', 2: '🥈', 3: '🥉' };
  return <span className="text-sm">{stars[num] || '🥉'}</span>;
}

function CredibilityBadge({ score }: { score: number }) {
  const base = 'px-1.5 py-0.5 rounded text-[10px] font-medium';
  if (score >= 80) return <span className={`${base} bg-green-100 text-green-700 dark:bg-green-900 dark:text-green-300`}>{score}</span>;
  if (score >= 60) return <span className={`${base} bg-yellow-100 text-yellow-700 dark:bg-yellow-900 dark:text-yellow-300`}>{score}</span>;
  return <span className={`${base} bg-red-100 text-red-700 dark:bg-red-900 dark:text-red-300`}>{score}</span>;
}

/* ------------------------------------------------------------------ */
/*  Expandable                                                        */
/* ------------------------------------------------------------------ */

function Expandable({ label, children }: { label: string; children: React.ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="border-t border-gray-200 dark:border-gray-700 pt-2 mt-2">
      <button
        onClick={() => setOpen(!open)}
        className="flex items-center gap-1 text-xs font-medium text-gray-600 dark:text-gray-300 hover:text-gray-900 dark:hover:text-white w-full"
      >
        <span className={`transition-transform ${open ? 'rotate-90' : ''}`}>▶</span>
        {label}
      </button>
      {open && <div className="mt-2">{children}</div>}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/*  IndicatorItem                                                     */
/* ------------------------------------------------------------------ */

function IndicatorItem({ label, value, signal, isPrice }: { label: string; value: number | null | undefined; signal: string; isPrice?: boolean }) {
  let val = '—';
  if (value !== undefined && value !== null) {
    if (typeof value === 'number') {
      if (isPrice && value >= 1) {
        val = new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(value);
      } else if (isPrice && value < 1) {
        val = value.toFixed(6);
      } else {
        val = value.toFixed(4);
      }
    } else {
      val = String(value);
    }
  }

  return (
    <div className="flex items-center justify-between bg-gray-50 dark:bg-gray-800 rounded px-2 py-1">
      <span className="text-xs text-gray-500 dark:text-gray-400">{label}</span>
      <div className="flex items-center gap-1.5">
        <span className="text-xs font-semibold text-gray-700 dark:text-gray-200">{val}</span>
        <SignalDot signal={signal} />
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/*  Cards                                                             */
/* ------------------------------------------------------------------ */

function PatternScoreBar({ score }: { score: number | null | undefined }) {
  if (score === null || score === undefined) return null;
  
  // score is between -1 and 1
  let colorClass = 'bg-gray-400';
  let textClass = 'text-gray-600 dark:text-gray-400';
  let label = 'Mixed Patterns';
  
  if (score > 0.3) {
    colorClass = 'bg-green-500';
    textClass = 'text-green-700 dark:text-green-400';
    label = 'Bullish Patterns';
  } else if (score < -0.3) {
    colorClass = 'bg-red-500';
    textClass = 'text-red-700 dark:text-red-400';
    label = 'Bearish Patterns';
  }

  // Calculate percentage for the bar (map -1..1 to 0..100)
  const percentage = ((score + 1) / 2) * 100;

  return (
    <div className="mt-2 mb-3">
      <div className="flex justify-between items-center mb-1 text-xs">
        <span className="font-semibold text-gray-600 dark:text-gray-300">Pattern Score</span>
        <span className={`font-medium ${textClass}`}>{label} ({score.toFixed(4)})</span>
      </div>
      <div className="w-full h-1.5 bg-gray-200 dark:bg-gray-700 rounded-full overflow-hidden">
        <div 
          className={`h-full ${colorClass} transition-all duration-300`} 
          style={{ width: `${Math.max(0, Math.min(100, percentage))}%` }}
        />
      </div>
    </div>
  );
}

function TechnicalCard({ report }: { report: TechnicalReport }) {
  return (
    <div className="border border-gray-200 dark:border-gray-700 rounded-lg p-4 bg-white dark:bg-gray-800 shadow-sm">
      {/* Header */}
      <div className="flex justify-between items-start mb-3">
        <div className="flex items-center gap-2 flex-wrap">
          <span className="font-bold text-lg text-gray-900 dark:text-white">{report.symbol}</span>
          <DirectionBadge direction={report.direction} />
          <span className="text-sm text-gray-500 dark:text-gray-400">Trend: {report.trendStrength ?? '—'}</span>
        </div>
        <div className="text-right text-sm text-gray-500 dark:text-gray-400">
          <div>Conf: {report.confidence ?? '—'}%</div>
          <div>{formatRelativeTime(report.createdAt)}</div>
        </div>
      </div>

      {/* Price Info */}
      <div className="grid grid-cols-3 gap-2 mb-3 bg-gray-50 dark:bg-gray-900 p-2 rounded">
        <div>
          <div className="text-xs text-gray-500 dark:text-gray-400">Current Price</div>
          <div className="font-semibold text-gray-900 dark:text-white">{formatPrice(report.currentPrice)}</div>
        </div>
        <div>
          <div className="text-xs text-gray-500 dark:text-gray-400">🎯 Target Bull</div>
          <div className="font-semibold text-green-600 dark:text-green-400">{formatPrice(report.priceTargetBullish)}</div>
        </div>
        <div>
          <div className="text-xs text-gray-500 dark:text-gray-400">🎯 Target Bear</div>
          <div className="font-semibold text-red-600 dark:text-red-400">{formatPrice(report.priceTargetBearish)}</div>
        </div>
      </div>

      {/* Timeframe Tags */}
      <div className="flex gap-1 mb-3 flex-wrap">
        {report.timeframes?.map((tf) => (
          <span key={tf} className="px-2 py-0.5 bg-blue-100 text-blue-700 dark:bg-blue-900 dark:text-blue-300 text-xs rounded">{tf}</span>
        ))}
      </div>

      {/* Key Indicators Grid */}
      <div className="grid grid-cols-2 gap-2 mb-3">
        <IndicatorItem label="RSI" value={report.rsi} signal={report.rsi !== null && report.rsi !== undefined ? (report.rsi < 30 ? 'bullish' : report.rsi > 70 ? 'bearish' : report.rsi < 45 ? 'bearish' : report.rsi > 55 ? 'bullish' : 'neutral') : 'neutral'} />
        <IndicatorItem label="MACD" value={report.macdHistogram} signal={(report.macdHistogram ?? 0) > 0 ? 'bullish' : 'bearish'} />
        <IndicatorItem label="ATR" value={report.atr} signal="neutral" isPrice />
        <IndicatorItem label="ADX" value={report.adx} signal={(report.adx ?? 0) > 25 ? 'bullish' : 'neutral'} />
        <div className="text-xs p-2 rounded bg-gray-50 dark:bg-gray-900 border border-gray-100 dark:border-gray-800">
          <div className="text-gray-500 dark:text-gray-400 mb-1">EMA 9</div>
          <div className="font-semibold text-gray-900 dark:text-white">{report.ema9 ? formatPrice(Number(report.ema9)) : '—'}</div>
        </div>
        <div className="text-xs p-2 rounded bg-gray-50 dark:bg-gray-900 border border-gray-100 dark:border-gray-800">
          <div className="text-gray-500 dark:text-gray-400 mb-1">EMA 21</div>
          <div className="font-semibold text-gray-900 dark:text-white">{report.ema21 ? formatPrice(Number(report.ema21)) : '—'}</div>
        </div>
      </div>

      {report.patternScore !== undefined && report.patternScore !== null && (
        <PatternScoreBar score={report.patternScore} />
      )}

      {/* Indicators Breakdown */}
      {report.indicatorsBreakdown && report.indicatorsBreakdown.length > 0 && (
        <div className="mb-3">
          <div className="text-xs font-semibold text-gray-600 dark:text-gray-300 mb-1">Signal Analysis:</div>
          {report.indicatorsBreakdown.map((ind, i) => (
            <div key={i} className="flex items-start gap-2 text-xs py-1 border-b border-gray-100 dark:border-gray-700 last:border-0">
              <SignalDot signal={ind.signal} />
              <span className="font-medium w-16 text-gray-700 dark:text-gray-200">{ind.indicator}</span>
              <span className="text-gray-600 dark:text-gray-400 flex-1">{ind.reason}</span>
            </div>
          ))}
        </div>
      )}

      {/* Volume Analysis */}
      {report.volumeAnalysis && (
        <div className="mb-3 bg-gray-50 dark:bg-gray-900 rounded p-2 text-xs">
          <span className="font-medium text-gray-700 dark:text-gray-200">Volume: </span>
          <span
            className={
              report.volumeAnalysis.signal === 'high'
                ? 'text-green-600 dark:text-green-400'
                : report.volumeAnalysis.signal === 'low'
                ? 'text-red-600 dark:text-red-400'
                : 'text-gray-600 dark:text-gray-400'
            }
          >
            {report.volumeAnalysis.interpretation ?? '—'}
            {report.volumeAnalysis.volumeRatio ? ` (${report.volumeAnalysis.volumeRatio.toFixed(1)}x avg)` : ''}
          </span>
        </div>
      )}

      {/* AI Summary */}
      {report.aiSummary && (
        <Expandable label="AI Analysis">
          <p className="text-sm text-gray-700 dark:text-gray-300 leading-relaxed">{report.aiSummary}</p>
        </Expandable>
      )}

      {/* Patterns */}
      {report.patternSummary && parsePatternSummary(report.patternSummary).length > 0 ? (
        <Expandable label="Pattern Summary">
          <div className="flex flex-wrap gap-1 mt-1">
            {parsePatternSummary(report.patternSummary).map((p: PatternSummaryItem, i: number) => {
              let badgeColor = 'bg-gray-100 text-gray-700 dark:bg-gray-700 dark:text-gray-300 border-gray-200 dark:border-gray-600';
              let icon = '🟡';
              if (p.signal === 'bullish') {
                badgeColor = 'bg-green-50 text-green-700 dark:bg-green-900/30 dark:text-green-300 border-green-200 dark:border-green-800';
                icon = '🟢';
              } else if (p.signal === 'bearish') {
                badgeColor = 'bg-red-50 text-red-700 dark:bg-red-900/30 dark:text-red-300 border-red-200 dark:border-red-800';
                icon = '🔴';
              }
              return (
                <span key={i} title={p.desc} className={`flex items-center gap-1 px-2 py-1 text-xs border rounded-md ${badgeColor}`}>
                  <span>{icon}</span>
                  <span>{p.name}</span>
                </span>
              );
            })}
          </div>
        </Expandable>
      ) : report.patternsDetected && Array.isArray(report.patternsDetected) && report.patternsDetected.length > 0 && (
        <div className="mt-2">
          <span className="text-xs text-gray-500 dark:text-gray-400">Patterns: </span>
          {report.patternsDetected.map((p) => (
            <span key={String(p)} className="ml-1 px-1.5 py-0.5 bg-purple-100 text-purple-700 dark:bg-purple-900 dark:text-purple-300 text-xs rounded">{String(p)}</span>
          ))}
        </div>
      )}
    </div>
  );
}

function SentimentCard({ report }: { report: SentimentReport }) {
  return (
    <div className="border border-gray-200 dark:border-gray-700 rounded-lg p-4 bg-white dark:bg-gray-800 shadow-sm">
      {/* Header */}
      <div className="flex justify-between items-start mb-3">
        <div className="flex items-center gap-2 flex-wrap">
          <span className="font-bold text-lg text-gray-900 dark:text-white">{report.symbol}</span>
          <SentimentBadge sentiment={report.sentiment} />
          <span className="text-sm text-gray-700 dark:text-gray-200">Score: {report.sentimentScore ?? '—'}</span>
        </div>
        <div className="text-right text-sm text-gray-500 dark:text-gray-400">
          <div>Conf: {report.confidence ?? '—'}%</div>
          <div>{formatRelativeTime(report.createdAt)}</div>
        </div>
      </div>

      {/* Stats Row */}
      <div className="grid grid-cols-3 gap-2 mb-3 bg-gray-50 dark:bg-gray-900 p-2 rounded text-sm">
        <div>
          <div className="text-xs text-gray-500 dark:text-gray-400">Articles</div>
          <div className="font-semibold text-gray-900 dark:text-white">{report.newsCount}</div>
        </div>
        <div>
          <div className="text-xs text-gray-500 dark:text-gray-400">Avg Credibility</div>
          <div className="font-semibold text-gray-900 dark:text-white">{report.avgCredibility ?? '—'}</div>
        </div>
        <div>
          <div className="text-xs text-gray-500 dark:text-gray-400">Sentiment</div>
          <div className={`font-semibold ${report.sentiment?.includes('bullish') ? 'text-green-600 dark:text-green-400' : report.sentiment?.includes('bearish') ? 'text-red-600 dark:text-red-400' : 'text-gray-600 dark:text-gray-400'}`}>
            {report.sentiment?.replace('_', ' ') ?? '—'}
          </div>
        </div>
      </div>

      {/* Source Breakdown */}
      {report.sourceBreakdown && Object.keys(report.sourceBreakdown).length > 0 && (
        <div className="mb-3">
          <div className="text-xs font-semibold text-gray-600 dark:text-gray-300 mb-1">Source Breakdown:</div>
          {Object.entries(report.sourceBreakdown).map(([tier, data]) => {
            const tierData = data as SourceBreakdownTier;
            return (
              <div key={tier} className="flex items-center justify-between text-xs py-1 border-b border-gray-100 dark:border-gray-700">
                <div className="flex items-center gap-1">
                  <TierIcon tier={tier} />
                  <span className="text-gray-700 dark:text-gray-200">{tier}</span>
                </div>
                <div className="flex gap-3 text-gray-500 dark:text-gray-400">
                  <span>{tierData.count} articles</span>
                  <span>Cred: {tierData.avgCredibility}</span>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Top News */}
      {report.topNews && report.topNews.length > 0 && (
        <div className="mb-3">
          <div className="text-xs font-semibold text-gray-600 dark:text-gray-300 mb-1">Top News by Credibility:</div>
          {report.topNews.slice(0, 3).map((item: TopNewsItem, i: number) => (
            <div key={i} className="py-1.5 border-b border-gray-100 dark:border-gray-700 last:border-0">
              <div className="flex items-start justify-between gap-2">
                <a href={item.url} target="_blank" rel="noopener noreferrer" className="text-xs text-blue-600 dark:text-blue-400 hover:underline flex-1 line-clamp-2 leading-tight">
                  {item.title}
                </a>
                <CredibilityBadge score={item.credibilityScore} />
              </div>
              <div className="flex items-center gap-2 mt-0.5">
                <TierBadge tier={item.sourceTier} />
                <span className="text-xs text-gray-400 dark:text-gray-500">{item.source}</span>
                <span className="text-xs text-gray-400 dark:text-gray-500">Rel: {item.relevanceScore}</span>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Key Events */}
      {report.keyEvents && report.keyEvents.length > 0 && (
        <div className="mb-3">
          <div className="text-xs font-semibold text-gray-600 dark:text-gray-300 mb-1">Key Events:</div>
          {report.keyEvents.map((event, i) => (
            <div key={i} className="text-xs text-gray-600 dark:text-gray-400 py-0.5 flex items-start gap-1">
              <span>•</span>
              <span>{event}</span>
            </div>
          ))}
        </div>
      )}

      {/* AI Summary */}
      {report.aiSummary && (
        <Expandable label="AI Sentiment Summary">
          <p className="text-sm text-gray-700 dark:text-gray-300 leading-relaxed">{report.aiSummary}</p>
        </Expandable>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/*  Paired Card                                                       */
/* ------------------------------------------------------------------ */

function PairedCard({ symbol, technical, sentiment }: { symbol: string; technical?: TechnicalReport; sentiment?: SentimentReport }) {
  const combined = useMemo(() => {
    if (!technical && !sentiment) return { action: '—', assessment: 'No data' };
    const tDir = technical?.direction;
    const sDir = sentiment?.sentiment;
    if (tDir === 'bullish' && (sDir === 'bullish' || sDir === 'very_bullish')) return { action: 'BUY', assessment: 'Strong Bullish Confluence' };
    if (tDir === 'bearish' && (sDir === 'bearish' || sDir === 'very_bearish')) return { action: 'SELL', assessment: 'Strong Bearish Confluence' };
    if (tDir === 'bullish' && sDir === 'neutral') return { action: 'HOLD / WATCH', assessment: 'Bullish Technical, Neutral Sentiment' };
    if (tDir === 'bearish' && sDir === 'neutral') return { action: 'HOLD / WATCH', assessment: 'Bearish Technical, Neutral Sentiment' };
    if (tDir === 'neutral' && (sDir === 'bullish' || sDir === 'very_bullish')) return { action: 'HOLD / WATCH', assessment: 'Neutral Technical, Bullish Sentiment' };
    if (tDir === 'neutral' && (sDir === 'bearish' || sDir === 'very_bearish')) return { action: 'HOLD / WATCH', assessment: 'Neutral Technical, Bearish Sentiment' };
    return { action: 'HOLD', assessment: 'Mixed Signals' };
  }, [technical, sentiment]);

  return (
    <div className="border border-gray-200 dark:border-gray-700 rounded-lg p-4 bg-white dark:bg-gray-800 shadow-sm">
      <div className="flex items-center justify-between mb-4">
        <div className="flex items-center gap-3">
          <span className="font-bold text-xl text-gray-900 dark:text-white">{symbol}</span>
          <span className="text-sm font-medium text-gray-600 dark:text-gray-300">{combined.assessment}</span>
        </div>
        <span className={`px-3 py-1 rounded text-sm font-bold ${combined.action.includes('BUY') ? 'bg-green-100 text-green-700 dark:bg-green-900 dark:text-green-300' : combined.action.includes('SELL') ? 'bg-red-100 text-red-700 dark:bg-red-900 dark:text-red-300' : 'bg-gray-100 text-gray-700 dark:bg-gray-700 dark:text-gray-300'}`}>
          {combined.action}
        </span>
      </div>
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {technical ? <TechnicalCard report={technical} /> : <div className="text-sm text-gray-500 dark:text-gray-400 p-4 border border-dashed border-gray-300 dark:border-gray-600 rounded">No technical report</div>}
        {sentiment ? <SentimentCard report={sentiment} /> : <div className="text-sm text-gray-500 dark:text-gray-400 p-4 border border-dashed border-gray-300 dark:border-gray-600 rounded">No sentiment report</div>}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/*  Main Page                                                         */
/* ------------------------------------------------------------------ */

export default function ReportsPage() {
  const supabase = useSupabase();
  const [activeTab, setActiveTab] = useState<TabKey>('technical');
  const [technicalReports, setTechnicalReports] = useState<TechnicalReport[]>([]);
  const [sentimentReports, setSentimentReports] = useState<SentimentReport[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  /* Filters */
  const [searchQuery, setSearchQuery] = useState('');
  const [directionFilter, setDirectionFilter] = useState('All');
  const [confidenceFilter, setConfidenceFilter] = useState('All');
  const [periodFilter, setPeriodFilter] = useState('Last 24h');
  const [sortBy, setSortBy] = useState('Newest');

  const fetchData = useCallback(async (isBackground = false) => {
    if (!isBackground) setLoading(true);
    setError(null);
    try {
      const [techRes, sentRes] = await Promise.all([
        supabase.from('technical_reports').select('*').order('created_at', { ascending: false }).limit(200),
        supabase.from('sentiment_reports').select('*').order('created_at', { ascending: false }).limit(200),
      ]);

      if (techRes.error) throw techRes.error;
      if (sentRes.error) throw sentRes.error;

      const mappedTech = (techRes.data ?? []).map((row: Record<string, unknown>) => snakeToCamel<TechnicalReport>(row));
      const mappedSent = (sentRes.data ?? []).map((row: Record<string, unknown>) => snakeToCamel<SentimentReport>(row));

      setTechnicalReports(mappedTech);
      setSentimentReports(mappedSent);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load reports');
    } finally {
      if (!isBackground) setLoading(false);
    }
  }, [supabase]);

  // Initial load
  useEffect(() => {
    fetchData();
  }, [fetchData]);

  // Auto-refresh every 5 minutes
  useEffect(() => {
    const interval = setInterval(() => {
      fetchData(true);
    }, 300000);
    return () => clearInterval(interval);
  }, [fetchData]);

  // Realtime subscription
  useEffect(() => {
    const channel = supabase.channel('reports_changes')
      .on('postgres_changes', { event: 'INSERT', schema: 'public', table: 'technical_reports' }, (payload) => {
        setTechnicalReports((prev) => {
          const newReport = snakeToCamel<TechnicalReport>(payload.new as Record<string, unknown>);
          if (prev.some(r => r.id === newReport.id)) return prev;
          return [newReport, ...prev].sort((a,b) => new Date(b.createdAt).getTime() - new Date(a.createdAt).getTime());
        });
      })
      .on('postgres_changes', { event: 'INSERT', schema: 'public', table: 'sentiment_reports' }, (payload) => {
        setSentimentReports((prev) => {
          const newReport = snakeToCamel<SentimentReport>(payload.new as Record<string, unknown>);
          if (prev.some(r => r.id === newReport.id)) return prev;
          return [newReport, ...prev].sort((a,b) => new Date(b.createdAt).getTime() - new Date(a.createdAt).getTime());
        });
      })
      .subscribe();

    return () => {
      supabase.removeChannel(channel);
    };
  }, [supabase]);

  const filteredTechnical = useMemo(() => {
    let data = [...technicalReports];
    if (searchQuery) {
      const q = searchQuery.toUpperCase();
      data = data.filter((r) => r.symbol.toUpperCase().includes(q));
    }
    if (directionFilter !== 'All') {
      data = data.filter((r) => r.direction === directionFilter.toLowerCase());
    }
    if (confidenceFilter !== 'All') {
      data = data.filter((r) => {
        const c = r.confidence ?? 0;
        if (confidenceFilter === 'High') return c >= 70;
        if (confidenceFilter === 'Medium') return c >= 40 && c < 70;
        if (confidenceFilter === 'Low') return c < 40;
        return true;
      });
    }
    if (periodFilter !== 'All') {
      const now = Date.now();
      data = data.filter((r) => {
        const t = new Date(r.createdAt).getTime();
        if (periodFilter === 'Last 1h') return now - t < 3600000;
        if (periodFilter === 'Last 6h') return now - t < 6 * 3600000;
        if (periodFilter === 'Last 24h') return now - t < 24 * 3600000;
        return true;
      });
    }
    if (sortBy === 'Newest') data.sort((a, b) => new Date(b.createdAt).getTime() - new Date(a.createdAt).getTime());
    if (sortBy === 'Oldest') data.sort((a, b) => new Date(a.createdAt).getTime() - new Date(b.createdAt).getTime());
    if (sortBy === 'Confidence High') data.sort((a, b) => (b.confidence ?? 0) - (a.confidence ?? 0));
    if (sortBy === 'Confidence Low') data.sort((a, b) => (a.confidence ?? 0) - (b.confidence ?? 0));
    return data;
  }, [technicalReports, searchQuery, directionFilter, confidenceFilter, periodFilter, sortBy]);

  const filteredSentiment = useMemo(() => {
    let data = [...sentimentReports];
    if (searchQuery) {
      const q = searchQuery.toUpperCase();
      data = data.filter((r) => r.symbol.toUpperCase().includes(q));
    }
    if (directionFilter !== 'All') {
      const map: Record<string, string[]> = {
        Bullish: ['bullish', 'very_bullish'],
        Bearish: ['bearish', 'very_bearish'],
        Neutral: ['neutral'],
      };
      const allowed = map[directionFilter];
      if (allowed) data = data.filter((r) => allowed.includes(r.sentiment));
    }
    if (confidenceFilter !== 'All') {
      data = data.filter((r) => {
        const c = r.confidence ?? 0;
        if (confidenceFilter === 'High') return c >= 70;
        if (confidenceFilter === 'Medium') return c >= 40 && c < 70;
        if (confidenceFilter === 'Low') return c < 40;
        return true;
      });
    }
    if (periodFilter !== 'All') {
      const now = Date.now();
      data = data.filter((r) => {
        const t = new Date(r.createdAt).getTime();
        if (periodFilter === 'Last 1h') return now - t < 3600000;
        if (periodFilter === 'Last 6h') return now - t < 6 * 3600000;
        if (periodFilter === 'Last 24h') return now - t < 24 * 3600000;
        return true;
      });
    }
    if (sortBy === 'Newest') data.sort((a, b) => new Date(b.createdAt).getTime() - new Date(a.createdAt).getTime());
    if (sortBy === 'Oldest') data.sort((a, b) => new Date(a.createdAt).getTime() - new Date(b.createdAt).getTime());
    if (sortBy === 'Confidence High') data.sort((a, b) => (b.confidence ?? 0) - (a.confidence ?? 0));
    if (sortBy === 'Confidence Low') data.sort((a, b) => (a.confidence ?? 0) - (b.confidence ?? 0));
    return data;
  }, [sentimentReports, searchQuery, directionFilter, confidenceFilter, periodFilter, sortBy]);

  const pairedData = useMemo(() => {
    const symbols = new Set<string>();
    filteredTechnical.forEach((r) => symbols.add(r.symbol));
    filteredSentiment.forEach((r) => symbols.add(r.symbol));

    const data = Array.from(symbols).map((symbol) => {
      const tech = filteredTechnical.find((r) => r.symbol === symbol);
      const sent = filteredSentiment.find((r) => r.symbol === symbol);
      
      // Use the latest timestamp from either report for sorting
      const tTime = tech ? new Date(tech.createdAt).getTime() : 0;
      const sTime = sent ? new Date(sent.createdAt).getTime() : 0;
      const latestTime = Math.max(tTime, sTime);

      return {
        symbol,
        technical: tech,
        sentiment: sent,
        latestTime,
      };
    });

    // Sort by latest time DESC
    return data.sort((a, b) => b.latestTime - a.latestTime);
  }, [filteredTechnical, filteredSentiment]);

  const lastUpdatedRaw = useMemo(() => {
    let max = 0;
    technicalReports.forEach(r => max = Math.max(max, new Date(r.createdAt).getTime()));
    sentimentReports.forEach(r => max = Math.max(max, new Date(r.createdAt).getTime()));
    return max;
  }, [technicalReports, sentimentReports]);

  return (
    <div className="flex min-h-screen">
      <Sidebar />
      <div className="flex-1 lg:pl-64">
        <Header />
        <main className="p-4 md:p-6">
          <div className="space-y-6">
            {/* Page Header */}
            <div className="flex items-center justify-between">
              <div>
                <h1 className="text-2xl font-bold text-gray-900 dark:text-white">Analysis Reports</h1>
                <p className="text-sm text-gray-500 dark:text-gray-400 mt-1">Technical analysis and sentiment reports for tracked assets</p>
              </div>
              <button
                onClick={() => fetchData(true)}
                className="px-4 py-2 bg-blue-600 hover:bg-blue-700 text-white rounded-lg text-sm font-medium transition-colors"
              >
                Refresh Now
              </button>
            </div>

            {/* Filter Bar */}
            <div className="sticky top-0 z-10 bg-gray-50/90 dark:bg-gray-900/90 backdrop-blur border border-gray-200 dark:border-gray-700 rounded-lg p-3 flex flex-wrap items-center gap-3">
              <div className="flex items-center gap-2">
                <span className="text-gray-500 dark:text-gray-400">🔍</span>
                <input
                  type="text"
                  placeholder="Symbol search"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  className="px-2 py-1 text-sm border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-800 text-gray-900 dark:text-white focus:outline-none focus:ring-2 focus:ring-blue-500"
                />
              </div>

              <div className="flex items-center gap-1 text-sm">
                <span className="text-gray-500 dark:text-gray-400">Direction:</span>
                <select
                  value={directionFilter}
                  onChange={(e) => setDirectionFilter(e.target.value)}
                  className="px-2 py-1 text-sm border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-800 text-gray-900 dark:text-white"
                >
                  <option>All</option>
                  <option>Bullish</option>
                  <option>Bearish</option>
                  <option>Neutral</option>
                </select>
              </div>

              <div className="flex items-center gap-1 text-sm">
                <span className="text-gray-500 dark:text-gray-400">Confidence:</span>
                <select
                  value={confidenceFilter}
                  onChange={(e) => setConfidenceFilter(e.target.value)}
                  className="px-2 py-1 text-sm border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-800 text-gray-900 dark:text-white"
                >
                  <option>All</option>
                  <option>High</option>
                  <option>Medium</option>
                  <option>Low</option>
                </select>
              </div>

              <div className="flex items-center gap-1 text-sm">
                <span className="text-gray-500 dark:text-gray-400">Period:</span>
                <select
                  value={periodFilter}
                  onChange={(e) => setPeriodFilter(e.target.value)}
                  className="px-2 py-1 text-sm border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-800 text-gray-900 dark:text-white"
                >
                  <option>All</option>
                  <option>Last 1h</option>
                  <option>Last 6h</option>
                  <option>Last 24h</option>
                </select>
              </div>

              <div className="flex items-center gap-1 text-sm">
                <span className="text-gray-500 dark:text-gray-400">Sort:</span>
                <select
                  value={sortBy}
                  onChange={(e) => setSortBy(e.target.value)}
                  className="px-2 py-1 text-sm border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-800 text-gray-900 dark:text-white"
                >
                  <option>Newest</option>
                  <option>Oldest</option>
                  <option>Confidence High</option>
                  <option>Confidence Low</option>
                </select>
              </div>

              <div className="flex items-center gap-1 ml-auto">
                <button
                  onClick={() => setActiveTab('technical')}
                  className={`px-3 py-1 text-sm rounded ${activeTab === 'technical' ? 'bg-blue-600 text-white' : 'bg-gray-200 text-gray-700 dark:bg-gray-700 dark:text-gray-200'}`}
                >
                  Technical
                </button>
                <button
                  onClick={() => setActiveTab('sentiment')}
                  className={`px-3 py-1 text-sm rounded ${activeTab === 'sentiment' ? 'bg-blue-600 text-white' : 'bg-gray-200 text-gray-700 dark:bg-gray-700 dark:text-gray-200'}`}
                >
                  Sentiment
                </button>
                <button
                  onClick={() => setActiveTab('paired')}
                  className={`px-3 py-1 text-sm rounded ${activeTab === 'paired' ? 'bg-blue-600 text-white' : 'bg-gray-200 text-gray-700 dark:bg-gray-700 dark:text-gray-200'}`}
                >
                  Paired View
                </button>
              </div>
            </div>

            {/* Content */}
            {loading ? (
              <div className="flex items-center justify-center py-12">
                <LoadingSpinner size="lg" />
              </div>
            ) : error ? (
              <EmptyState title="Failed to load reports" description={error} />
            ) : (
              <>
                {activeTab === 'technical' && (
                  <>
                    {filteredTechnical.length === 0 ? (
                      <EmptyState title="No technical reports" description="Try adjusting your filters or run an analysis." />
                    ) : (
                      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                        {filteredTechnical.map((report) => (
                          <TechnicalCard key={report.id} report={report} />
                        ))}
                      </div>
                    )}
                  </>
                )}

                {activeTab === 'sentiment' && (
                  <>
                    {filteredSentiment.length === 0 ? (
                      <EmptyState title="No sentiment reports" description="Try adjusting your filters or run an analysis." />
                    ) : (
                      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                        {filteredSentiment.map((report) => (
                          <SentimentCard key={report.id} report={report} />
                        ))}
                      </div>
                    )}
                  </>
                )}

                {activeTab === 'paired' && (
                  <>
                    {pairedData.length === 0 ? (
                      <EmptyState 
                        title="No new reports" 
                        description={`last updated ${lastUpdatedRaw ? formatRelativeTime(new Date(lastUpdatedRaw).toISOString()) : 'never'}`} 
                      />
                    ) : (
                      <div className="space-y-6">
                        {pairedData.map(({ symbol, technical, sentiment }) => (
                          <PairedCard key={symbol} symbol={symbol} technical={technical} sentiment={sentiment} />
                        ))}
                      </div>
                    )}
                  </>
                )}
              </>
            )}
          </div>
        </main>
      </div>
    </div>
  );
}
