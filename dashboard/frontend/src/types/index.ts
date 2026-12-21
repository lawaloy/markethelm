// API Response Types

export interface IndexData {
  stocks: number;
  avgChange: number;
  gainers: number;
  losers: number;
}

export interface MarketOverview {
  date: string;
  quoteTimeStart?: string | null;
  quoteTimeEnd?: string | null;
  totalStocks: number;
  gainers: number;
  losers: number;
  unchanged: number;
  averageChange: number;
  maxChange: number;
  minChange: number;
  indices: Record<string, IndexData>;
}

export interface StockMover {
  symbol: string;
  name: string;
  price: number;
  change: number;
  changePercent: number;
  volume: number;
  quoteTimestamp?: string | null;
}

export interface QuoteMeta {
  source: 'saved' | 'lookup';
  as_of: string | null;
  retrieved_at?: string | null;
}

export interface MoversResponse {
  type: string;
  data: StockMover[];
}

export interface ProjectionsSummary {
  date: string;
  targetDate: string;
  totalProjections: number;
  averageConfidence: number;
  expectedMarketMove: number;
  sentiment: string;
  recommendations: Record<string, number>;
  trends: Record<string, number>;
  riskProfile: Record<string, number>;
}

export interface Opportunity {
  symbol: string;
  name: string;
  currentPrice: number;
  targetPrice: number;
  expectedChange: number;
  confidence: number;
  risk: string;
  /** Analyst rating (STRONG BUY / BUY / HOLD / SELL / STRONG SELL). */
  recommendation: string;
  /** Directional bias (Bullish / Bearish / Neutral) — not the rating filter. */
  trend: string;
  reason: string;
  volume: number;
  momentum?: number;
  volatility?: number;
}

export interface OpportunitiesResponse {
  type: string;
  count: number;
  opportunities: Opportunity[];
}

export interface CurrentData {
  price: number;
  change: number;
  changePercent: number;
  volume: number;
  marketCap?: number;
}

export interface ProjectionData {
  targetDate: string;
  targetPrice: number;
  expectedChange: number;
  confidence: number;
  recommendation: string;
  risk: string;
  trend: string;
}

export interface TechnicalData {
  momentum?: number;
  volatility?: number;
  rsi?: number;
}

export interface StockDetail {
  symbol: string;
  name: string;
  currentData: CurrentData;
  projection?: ProjectionData;
  technical?: TechnicalData;
}

export interface HistoricalPoint {
  date: string;
  close: number;
  change: number;
  volume: number;
  projection?: {
    targetPrice: number;
    confidence: number;
    recommendation: string;
  };
}

export interface HistoricalData {
  symbol: string;
  data: HistoricalPoint[];
}

export interface DailySummaryPoint {
  date: string;
  totalProjections: number;
  averageConfidence: number;
  expectedMarketMove: number;
  sentiment: string;
  strongBuy: number;
  buy: number;
  hold: number;
  sell: number;
  strongSell: number;
}

export interface HistoricalSummaryResponse {
  dates: string[];
  data: DailySummaryPoint[];
  firstDate: string;
  lastDate: string;
  symbols?: string[];
  names?: Record<string, string>;
}

export interface RunProjection {
  symbol: string;
  name: string;
  recommendation: string;
  confidence: number | null;
  expectedChange: number | null;
  currentPrice: number | null;
  targetPrice: number | null;
  targetLow: number | null;
  targetHigh: number | null;
  risk: string;
  reason: string;
}

export interface RunProjectionsResponse {
  date: string;
  totalProjections: number;
  projections: RunProjection[];
}

export interface AccuracyAggregate {
  count: number;
  meanAbsErrorPct: number | null;
  medianAbsErrorPct: number | null;
  directionalAccuracyPct: number | null;
  bandCoveragePct: number | null;
  meanConfidence: number | null;
  calibrationGapPct: number | null;
}

export interface ProjectionAccuracyResponse {
  summary: {
    schemaVersion: number;
    calendar: string;
    horizonSessions: number;
    projectionCount: number;
    validProjectionCount: number;
    sampleCount: number;
    invalidCount: number;
    pendingCount: number;
    missingActualCount: number;
    evaluationCoveragePct: number | null;
    meanAbsErrorPct: number | null;
    medianAbsErrorPct: number | null;
    directionalAccuracyPct: number | null;
    bandCoveragePct: number | null;
    meanConfidence: number | null;
    calibrationGapPct: number | null;
    byRecommendation: Record<string, AccuracyAggregate>;
    byConfidenceBand: Record<string, AccuracyAggregate>;
  };
  samples: Array<{
    symbol: string;
    runDate: string;
    targetDate: string;
    actualDate: string;
    current: number | null;
    predicted: number;
    actual: number;
    absErrorPct: number;
    signedErrorPct: number;
    directionCorrect: boolean | null;
    bandHit: boolean | null;
    confidence: number | null;
    confidenceBand: string;
    recommendation: string;
  }>;
  samplesTruncated: boolean;
}

export interface MarketSummaryResponse {
  date: string;
  summary: string;
  source: 'ai' | 'demo';
}

export type AlertNotification = 'log' | 'email' | 'webhook';
export type AlertOperator = 'less_than' | 'greater_than';
export type WebhookFormat = 'json' | 'slack' | 'discord';
export type AlertConditionType =
  'price_threshold' | 'rsi_threshold' | 'screening_match' | 'compound';

export interface AlertCondition {
  type: AlertConditionType;
  symbol?: string;
  operator?: AlertOperator;
  value?: number;
  period?: number;
  filters?: Record<string, number>;
  op?: 'and' | 'or';
  conditions?: AlertCondition[];
}

export interface AlertRule {
  id: string;
  name: string;
  enabled: boolean;
  condition: AlertCondition;
  notifications: AlertNotification[];
  email_to?: string;
  webhook_url?: string;
  webhook_format?: WebhookFormat;
  cooldown_minutes?: number;
}

export interface AlertDefaults {
  email_to?: string;
  /** Write-only from the UI — never returned by the API after save. */
  webhook_url?: string;
  webhook_format?: WebhookFormat;
  notify_email?: boolean;
  notify_webhook?: boolean;
}

export interface AlertsConfig {
  defaults?: AlertDefaults;
  alerts: AlertRule[];
}

export interface ChannelStatus {
  email_smtp: boolean;
  email_recipients: boolean;
  webhook_url: boolean;
}

export interface AlertsConfigResponse {
  exists: boolean;
  config: AlertsConfig;
  channels: ChannelStatus;
}

export interface AlertTestResponse {
  alert_id: string;
  status: string;
  notifiers: string[];
  previews?: Array<{ notifier: string; payload: unknown }>;
}

export interface AlertDeliveryStatus {
  alert_id: string;
  channel: string;
  success: boolean;
  test: boolean;
  timestamp: string;
  error?: string | null;
}

export interface AlertsStatus {
  checks_on_fetch: boolean;
  last_data_date: string | null;
  tracked_symbols: string[];
  active_watches: number;
  last_triggered_at: string | null;
  latest_deliveries: AlertDeliveryStatus[];
}

export interface AlertsRunResponse {
  triggered: number;
  last_data_date: string | null;
  events: Array<{ alert_id: string; alert_name: string; symbols: string[] }>;
  message: string | null;
}

export interface User {
  id: string;
  email: string;
  created_at: string;
  email_verified?: boolean;
  terms_version?: string | null;
  terms_accepted_at?: string | null;
  /** Version of the Terms and Privacy Policy the server currently serves. */
  current_terms_version?: string;
  /** True when the account has not accepted `current_terms_version`. */
  requires_terms_reacceptance?: boolean;
}

export type LegalDocumentKind = 'terms' | 'privacy';

export type LegalBlock =
  | { type: 'heading'; text: string }
  | { type: 'paragraph'; text: string }
  | { type: 'list'; items: string[] };

export interface LegalDocument {
  kind: LegalDocumentKind;
  title: string;
  version: string;
  draft: boolean;
  blocks: LegalBlock[];
  unset_settings: string[];
}

export interface RegisterRequest {
  email: string;
  password: string;
  accept_terms: boolean;
  terms_version?: string;
  invite_code?: string;
}

/** Public closed-pilot flags from `GET /api/auth/sign-up`; never includes the code or allowlist. */
export interface SignUpStatus {
  closed_pilot: boolean;
  invite_code_enabled: boolean;
  invite_code_required: boolean;
}

export interface AuthResponse {
  access_token: string;
  token_type: string;
  user: User;
}

export type OnboardingStepName = 'data_source' | 'first_collection' | 'first_watch';

export interface OnboardingRefreshSnapshot {
  is_running: boolean;
  last_status: string | null;
  progress: string | null;
  error_code: string | null;
  started_at: string | null;
  last_refresh: string | null;
}

export interface OnboardingStatus {
  mode: 'local' | 'account';
  show: boolean;
  dismissed: boolean;
  completed: boolean;
  current_step: OnboardingStepName | null;
  steps: {
    data_source: {
      done: boolean;
      provider: string;
      key_configured: boolean;
      key_rejected: boolean;
      can_configure: boolean;
    };
    first_collection: {
      done: boolean;
      latest_date: string | null;
      needs_fetch: boolean;
      refresh: Partial<OnboardingRefreshSnapshot>;
    };
    first_watch: { done: boolean; active_watches: number };
  };
}

export interface DataSourceCheck {
  ok: boolean;
  code: string;
  message: string;
}
