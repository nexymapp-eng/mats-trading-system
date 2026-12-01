// MATS Dashboard — display-shape types matching the HTML mock data shapes

export type AgentColor = 'azure' | 'mint' | 'amber' | 'violet' | 'coral' | 'cyan';
export type AgentRuntimeStatus = 'running' | 'degraded' | 'stopped';

export interface AgentCardData {
  name: string;
  port: number;
  role: string;
  icon: string;
  color: AgentColor;
  status: AgentRuntimeStatus;
  uptime: number;
  resp: number;
  lastCheck: string;
  fails: number;
}

export interface WatchlistRowData {
  symbol: string;
  name: string;
  type: 'crypto' | 'stock';
  price: number | null;
  chg: number | null;
  shariah: 'halal' | 'haram' | 'unclassified';
  method: string;
  reason: string;
  conf: number | null;
  scan: number;
  lastScan: string;
  cooldown: number; // seconds remaining (0 = ready)
  priority: string;
}

export interface TradeTechnical {
  rsi: number | null;
  macd: string;
  adx: number | null;
  ema9?: number | null;
  ema21?: number | null;
  confidence: number | null;
  direction: string | null;
  trend: string;
}

export interface TradeSentiment {
  score: number | null;
  label: string;
  confidence: number | null;
  news: number;
  credibility: number | null;
}

export interface TradeShariah {
  status: 'halal' | 'haram' | 'unclassified';
  method: string;
  confidence: number | null;
}

export interface TradeRisk {
  size: number;
  kelly: number;
  heat: number;
  method: string;
}

export interface TradeSmartExit {
  score: number;
  action: string;
}

export interface TradeRowData {
  id: string;
  symbol: string;
  type: string;
  direction: 'buy' | 'sell';
  status: 'open' | 'closed' | 'cancelled';
  entry: number;
  current: number | null;
  qty: number;
  sl: number | null;
  slOriginal?: number | null;
  version?: number | null;
  tp1?: number | null;
  tp2?: number | null;
  tp3?: number | null;
  tp1Hit?: boolean;
  tp2Hit?: boolean;
  score: number;
  rr: number | null;
  opened: string;
  regime?: string | null;
  mtf?: { m15: string; h1: string; h4: string };
  mtfAligned?: boolean;
  pattern?: string;
  patternScore?: number;
  correlation?: number | null;
  vwap?: string | null;
  technical: TradeTechnical;
  sentiment: TradeSentiment;
  shariah: TradeShariah;
  risk: TradeRisk;
  smartExit: TradeSmartExit;
  rationale: string;
  closeReason?: string | null;
  pnl?: number | null;
  pnlPct?: number | null;
  closedAt?: string;
  rawOpenedAt?: string;
  rawClosedAt?: string | null;
  partialCloses: TradePartialCloseAudit[];
  modifications: TradeModificationAudit[];
  aiWhyWrong?: string | null;
  marketRegime?: string | null;
  vwapSignal?: string | null;
}

export interface TradePartialCloseAudit {
  id: string;
  closeType: string;
  quantity: number | null;
  closePrice: number | null;
  pnl: number | null;
  pnlPct: number | null;
  notes: string | null;
  closedAt: string;
}

export interface TradeModificationAudit {
  id: string;
  field: string;
  oldValue: unknown;
  newValue: unknown;
  rationale: string | null;
  modifiedAt: string;
}

export interface ReportFeedItemData {
  time: string;
  symbol: string;
  kind: 'technical' | 'sentiment' | 'shariah';
  // kind-specific fields
  rsi?: number | null;
  adx?: number | null;
  pattern?: string;
  trend?: string;
  direction?: string | null;
  confidence?: number | null;
  score?: number | null;
  label?: string;
  news?: number;
  credibility?: number | null;
  status?: string;
  method?: string;
  action: string;
  aiWhyWrong?: string | null;
  marketRegime?: string | null;
  vwapSignal?: string | null;
  aiSummary?: string | null;
}

export interface AlertFeedItemData {
  id: string;
  sev: 'info' | 'warning' | 'error' | 'critical';
  cat: string;
  title: string;
  msg: string;
  time: string;
  telegram: boolean;
  read: boolean;
}

export interface PortfolioData {
  initial: number;
  cash: number;
  deployed: number;
  equity: number;
  dailyPnl: number;
  totalPnl: number;
  totalPnlPct: number;
  heatPct: number;
  heatCap: number;
  circuitBreaker: boolean;
  manualPause: boolean;
  haltReason: string | null;
  pauseReason: string | null;
  dailyLossThreshold: number;
  openPositions: number;
  maxPositions: number;
  activeCooldowns: number;
}

export interface PeriodPerformanceData {
  periodLabel: string;
  days: number;
  totalTradesOpened: number;
  winningTrades: number;
  losingTrades: number;
  winRatePct: number;
  totalPnl: number;
}

export interface RiskConstantPair {
  k: string;
  v: string;
}

export type PageId = 'overview' | 'trades' | 'watchlist' | 'performance' | 'reports' | 'system' | 'broker' | 'alerts';

export interface PageMeta {
  title: string;
  sub: string;
}
