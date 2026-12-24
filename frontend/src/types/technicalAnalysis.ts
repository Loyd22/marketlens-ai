/** TypeScript contracts matching the technical analysis API. */

import type {
  SeriesMetadata,
  Timeframe,
} from './marketData'

// Supported single-period indicators.
export type SingleIndicatorType =
  | 'sma'
  | 'ema'
  | 'rsi'
  | 'atr'

// Lahat ng supported numerical indicators.
export type IndicatorType =
  | SingleIndicatorType
  | 'macd'

// Availability ng isang calculation result.
export type AnalysisAvailability =
  | 'available'
  | 'partially_available'
  | 'insufficient_history'
  | 'no_data'

// Supported historical data quality warnings.
export type QualityWarningCode =
  | 'limited_warmup'
  | 'suspected_missing_candles'
  | 'unknown_gap'
  | 'coverage_unverified'

// Configuration para sa single-period indicators.
export interface SinglePeriodParameters {
  period: number
}

// Configuration para sa MACD.
export interface MACDParameters {
  fast_period: number
  slow_period: number
  signal_period: number
}

// Request para sa SMA, EMA, RSI, o ATR.
export interface SingleIndicatorRequest
  extends SinglePeriodParameters {
  type: SingleIndicatorType
}

// Request para sa MACD.
export interface MACDRequest
  extends MACDParameters {
  type: 'macd'
}

// Supported configurations sa API request.
export type IndicatorRequest =
  | SingleIndicatorRequest
  | MACDRequest

// Kumpletong request na ipapadala sa FastAPI.
export interface TechnicalAnalysisRequest {
  series_id: number
  timeframe: Timeframe
  start: string
  end: string
  indicators: IndicatorRequest[]
  market_structure: boolean
}

// Requested output range at effective analysis cutoff.
export interface AnalysisRange {
  start: string
  end: string
  as_of: string
}

// Isang data quality warning at optional affected interval.
export interface QualityWarning {
  code: QualityWarningCode
  message: string
  affected_start: string | null
  affected_end: string | null
}

// Overall availability at quality warnings.
export interface DataQuality {
  availability: AnalysisAvailability
  warnings: QualityWarning[]
}

// Calculation boundaries at historical warm-up metadata.
export interface CalculationMetadata {
  calculation_start: string | null
  output_start: string
  output_end: string

  warmup_requested: number
  warmup_used: number
  input_candle_count: number

  calculation_version: string
}

// Isang single-value indicator point.
export interface IndicatorPoint {
  open_time: string
  available_at: string
  value: number | null
}

// Isang MACD calculation point.
export interface MACDPoint {
  open_time: string
  available_at: string

  macd: number | null
  signal: number | null
  histogram: number | null
}

// Shared fields ng numerical indicator results.
interface BaseIndicatorResult {
  indicator_id: string
  availability: AnalysisAvailability
  metadata: CalculationMetadata
  warnings: QualityWarning[]
}

// Result ng SMA, EMA, RSI, o ATR.
export interface SingleIndicatorResult
  extends BaseIndicatorResult {
  type: SingleIndicatorType
  parameters: SinglePeriodParameters
  points: IndicatorPoint[]
}

// Result ng MACD calculation.
export interface MACDResult
  extends BaseIndicatorResult {
  type: 'macd'
  parameters: MACDParameters
  points: MACDPoint[]
}

// Lahat ng supported numerical indicator results.
export type NumericalIndicatorResult =
  | SingleIndicatorResult
  | MACDResult

// Market swing identity.
export type SwingType = 'high' | 'low'

// Classification ng confirmed market swing.
export type SwingClassification =
  | 'initial'
  | 'hh'
  | 'lh'
  | 'hl'
  | 'll'
  | 'equal_high'
  | 'equal_low'

// Direction ng market structure.
export type MarketStructureDirection =
  | 'bullish'
  | 'bearish'
  | 'undetermined'

// Supported candidate price levels.
export type LevelType =
  | 'support'
  | 'resistance'

// Confirmed historical swing event.
export interface SwingEvent {
  type: SwingType
  classification: SwingClassification

  // Decimal string para hindi mawala ang exact price precision.
  price: string

  pivot_open_time: string
  confirmation_open_time: string
  available_at: string
}

// Candidate support o resistance level.
export interface CandidateLevel {
  type: LevelType
  price: string

  source_pivot_open_time: string
  available_at: string
}

// Current confirmed market structure state.
export interface MarketStructureState {
  trend: MarketStructureDirection

  latest_high_classification:
    | SwingClassification
    | null

  latest_low_classification:
    | SwingClassification
    | null

  latest_swing_high: SwingEvent | null
  latest_swing_low: SwingEvent | null

  as_of: string
}

// Complete market structure calculation result.
export interface MarketStructureResult {
  events: SwingEvent[]
  state: MarketStructureState
  candidate_levels: CandidateLevel[]

  availability: AnalysisAvailability
  metadata: CalculationMetadata
  warnings: QualityWarning[]
}

// Data identity at calculation provenance.
export interface AnalysisProvenance {
  input_fingerprint: string
  output_fingerprint: string

  fingerprint_version: string
  calculation_version: string

  input_candle_count: number
  warmup_candle_count: number
  output_candle_count: number

  first_input_open_time: string | null
  last_input_open_time: string | null

  computed_at: string

  snapshot_mode: 'repeatable_read'
  revision_policy: 'latest_canonical'
}

// Complete JSON response mula sa technical analysis API.
export interface TechnicalAnalysisResponse {
  series_id: number
  series: SeriesMetadata

  timeframe: Timeframe
  analysis_range: AnalysisRange

  indicators: NumericalIndicatorResult[]

  market_structure: MarketStructureResult | null

  data_quality: DataQuality

  calculation_version: string

  provenance: AnalysisProvenance
}