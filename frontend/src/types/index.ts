// MATS Frontend Dashboard - TypeScript Interfaces
// Based on data-model.md from specs/007-frontend-dashboard

// Portfolio entity - subscribed via Supabase Realtime
export interface Portfolio {
  id: string;
  balance: number;
  initialCapital?: number;
  dailyPnl: number;
  totalPnl: number;
  isTradingHalted: boolean;
  haltReason: string | null;
  isTradingPaused: boolean;
  pauseReason: string | null;
  updatedAt: string;
}

// Position entity - active trade
export interface Position {
  id: string;
  symbol: string;
  side: 'long' | 'short';
  entryPrice: number;
  currentPrice: number;
  quantity: number;
  unrealizedPnl: number;
  stopLoss: number;
  takeProfit: number;
  openedAt: string;
}

// Trade entity - completed trade record
export interface Trade {
  id: string;
  symbol: string;
  side: 'long' | 'short';
  entryPrice: number;
  exitPrice: number | null;
  quantity: number;
  stopLoss: number | null;
  takeProfit: number | null;
  pnl: number;
  outcome: 'win' | 'loss' | null;
  technicalReportId: string | null;
  sentimentReportId: string | null;
  shariahCheckId: string | null;
  decisionScore: number | null;
  decisionRationale: string | null;
  status: string;
  version?: number | null;
  riskAssessmentId?: string | null;
  riskScore?: number | null;
  smartExitTriggered?: boolean;
  smartExitSignalId?: string | null;
  closeReason?: string | null;
  capitalAtRisk?: number | null;
  openedAt: string;
  closedAt: string | null;
  // Computed display fields
  entryAmount?: number; // entryPrice * quantity
  pnlPct?: number | null; // pnl as % of entryAmount
  // Real-time fields injected from /trades/prices
  currentPrice?: number;
  unrealizedPnlPct?: number;
  distanceToSlPct?: number;
  distanceToTpPct?: number;
  priceDirection?: 'up' | 'down';
  realizedPnl?: number;
  tp1Hit?: boolean;
  tp2Hit?: boolean;
  trailingStopActive?: boolean;
  mtfAlignmentScore?: number;
  raw?: Record<string, unknown>;
  riskAssessment?: Record<string, unknown> | null;
  smartExitSignal?: Record<string, unknown> | null;
  partialCloses?: Record<string, unknown>[];
  modifications?: Record<string, unknown>[];
  technicalReport?: Record<string, unknown> | null;
  sentimentReport?: Record<string, unknown> | null;
  shariahClassification?: Record<string, unknown> | null;
}

// AgentStatus entity - real-time health status
export interface AgentStatus {
  agentId: string;
  agentName: string;
  status: 'running' | 'stopped' | 'error' | 'degraded';
  lastSeen: string;
  uptimeSeconds: number;
  responseTimeMs?: number | null;
  consecutiveFailures?: number | null;
  uptimePct?: number | null;
  history?: Record<string, unknown>[];
}

// AgentLog entity - recent log entries
export interface AgentLog {
  id: string;
  agentId: string;
  level: 'debug' | 'info' | 'warn' | 'error';
  message: string;
  timestamp: string;
}

// SystemAlert entity - notifications
export interface SystemAlert {
  id: string;
  severity: 'critical' | 'warning' | 'info';
  message: string;
  read: boolean;
  createdAt: string;
}

// WatchlistItem entity - asset monitoring
export interface WatchlistItem {
  id: string;
  symbol: string;
  name: string;
  shariahStatus: 'halal' | 'haram' | 'unclassified';
}

// PerformanceMetrics entity - computed/aggregated stats
export interface PerformanceMetrics {
  totalTrades: number;
  winCount: number;
  lossCount: number;
  winRate: number;
  totalPnl: number;
  sharpeRatio: number;
  maxDrawdown: number;
  periodStart: string;
  periodEnd: string;
}

// Connection status for Supabase Realtime
export type ConnectionStatus = 'connected' | 'reconnecting' | 'disconnected';

// Time range selector options
export type TimeRange = '7d' | '30d' | 'all-time';

// Filter options for trade history
export interface TradeFilters {
  dateRange: {
    start: Date | null;
    end: Date | null;
  };
  symbol: string | null;
  outcome: 'win' | 'loss' | null;
}

export interface IndicatorBreakdown {
  indicator: string;
  value: number | { ema9: number; ema21: number; ema50: number };
  signal: 'bullish' | 'bearish' | 'neutral';
  reason: string;
}

export interface VolumeAnalysis {
  currentVolume?: number;
  avgVolume20?: number;
  volumeRatio?: number;
  signal: 'high' | 'low' | 'normal' | 'unknown';
  interpretation?: string;
  ratio?: number;
}

// Technical Report entity - from technical_reports table
export interface TechnicalReport {
  id: string;
  symbol: string;
  assetType: string;
  timeframes: string[];
  rsi: number | null;
  macdValue: number | null;
  macdSignal: number | null;
  macdHistogram: number | null;
  bollingerUpper: number | null;
  bollingerMiddle: number | null;
  bollingerLower: number | null;
  ema9: number | null;
  ema21: number | null;
  ema50: number | null;
  ema200: number | null;
  atr: number | null;
  adx: number | null;
  stochasticRsi: number | null;
  volumeTrend: string | null;
  patternsDetected: unknown[];
  fibonacciLevels: Record<string, number>;
  supportLevels: number[];
  resistanceLevels: number[];
  aiSummary: string | null;
  direction: 'bullish' | 'bearish' | 'neutral' | null;
  confidence: number | null;
  createdAt: string;
  patternScore?: number | null;
  patternSummary?: string | null;
  // Enhanced fields (API response only)
  currentPrice?: number;
  priceTargetBullish?: number;
  priceTargetBearish?: number;
  trendStrength?: string;
  indicatorsBreakdown?: IndicatorBreakdown[];
  volumeAnalysis?: VolumeAnalysis;
}

export interface TopNewsItem {
  title: string;
  source: string;
  sourceTier: number;
  publishedAt: string;
  credibilityScore: number;
  relevanceScore: number;
  url: string;
}

export interface SourceBreakdownTier {
  count: number;
  sources: string[];
  avgCredibility: number;
}

// Sentiment Report entity - from sentiment_reports table
export interface SentimentReport {
  id: string;
  symbol: string;
  newsCount: number;
  newsItemIds: string[];
  avgCredibility: number | null;
  sentiment: 'very_bullish' | 'bullish' | 'neutral' | 'bearish' | 'very_bearish';
  sentimentScore: number | null;
  keyEvents: string[];
  aiSummary: string | null;
  confidence: number | null;
  createdAt: string;
  // Enhanced fields (API response only)
  sourceBreakdown?: Record<string, SourceBreakdownTier>;
  topNews?: TopNewsItem[];
  totalArticlesAnalyzed?: number;
}

// User preferences persisted to localStorage
export interface UserPreferences {
  theme: 'light' | 'dark' | 'system';
  tradeFilters: TradeFilters;
  selectedTimeRange: TimeRange;
}

// Status summary from orchestrator
export interface StatusSummary {
  allHealthy: boolean;
  circuitBreakerActive: boolean;
  lastScanTime: string | null;
  nextScanSeconds: number;
  capitalDeployed: number;
  capitalLimit: number;
  capitalAvailable: number;
  capitalPct: number;
  openPositions: number;
  portfolioBalance: number;
  gemmaCallsToday: number;
  gemmaLimit: number;
  tradesToday: number;
  pnlToday: number;
}

// Scanner state
export interface ScannerState {
  isRunning: boolean;
  nextScanSeconds: number;
  assetsCount: number;
}

// Daily P&L for calendar heatmap
export interface DailyPnL {
  date: string;
  pnl: number;
  tradeCount: number;
}

// Enhanced watchlist item with analysis data
export interface EnhancedWatchlistItem {
  id: string;
  symbol: string;
  name: string;
  assetType: 'crypto' | 'us_stock' | 'gulf_stock' | 'stock';
  shariahStatus: 'halal' | 'haram' | 'unclassified';
  lastScannedAt: string | null;
  priority: number;
  scanIntervalMinutes?: number;
  technicalDirection: string | null;
  technicalConfidence: number | null;
  sentiment: string | null;
  sentimentConfidence: number | null;
  cooldown: {
    isBlocked: boolean;
    reason: string;
    unblocksAt: string | null;
    remainingText: string | null;
  };
  shariahMethod?: string | null;
  shariahConfidence?: number | null;
  shariahReason?: string | null;
  currentPrice?: number | null;
  priceChangePct?: number | null;
}

// Alert with category
export interface AlertWithCategory {
  id: string;
  severity: 'critical' | 'error' | 'warning' | 'info';
  category: 'agent_down' | 'circuit_breaker' | 'trade' | 'trade_filter' | 'system' | 'cooldown' | 'risk_management' | 'smart_exit';
  title: string;
  message: string;
  read: boolean;
  telegramSent?: boolean;
  createdAt: string;
}

// Trade filter log entry
export interface TradeFilterLog {
  id: string;
  symbol: string;
  filterName: string;
  reason: string;
  createdAt: string;
}
