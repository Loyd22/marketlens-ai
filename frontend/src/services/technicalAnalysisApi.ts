/** HTTP client and runtime validation for technical analysis. */

import {
  isAwareTimestamp,
  isRecord,
  isSeriesMetadata,
  isTimeframe,
} from './marketDataApi'

import type {
  AnalysisProvenance,
  CalculationMetadata,
  CandidateLevel,
  IndicatorPoint,
  IndicatorRequest,
  MACDPoint,
  MarketStructureResult,
  NumericalIndicatorResult,
  QualityWarning,
  SwingEvent,
  TechnicalAnalysisRequest,
  TechnicalAnalysisResponse,
} from '../types/technicalAnalysis'


const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL ||
  'http://127.0.0.1:8000'

const API_PATH =
  '/api/v1/technical-analysis/calculate'

const AVAILABILITY = [
  'available',
  'partially_available',
  'insufficient_history',
  'no_data',
] as const

const WARNING_CODES = [
  'limited_warmup',
  'suspected_missing_candles',
  'unknown_gap',
  'coverage_unverified',
] as const

const SINGLE_INDICATORS = [
  'sma',
  'ema',
  'rsi',
  'atr',
] as const

const SWING_TYPES = [
  'high',
  'low',
] as const

const SWING_CLASSIFICATIONS = [
  'initial',
  'hh',
  'lh',
  'hl',
  'll',
  'equal_high',
  'equal_low',
] as const

const STRUCTURE_DIRECTIONS = [
  'bullish',
  'bearish',
  'undetermined',
] as const

const LEVEL_TYPES = [
  'support',
  'resistance',
] as const

const MAX_OUTPUT_CANDLES = 2000
const MAX_WARMUP_CANDLES = 5000
const MAX_INPUT_CANDLES = 7000
const MAX_INDICATORS = 10


// Kumakatawan sa HTTP o network failure ng analysis API.
export class TechnicalAnalysisApiError extends Error {
  readonly status: number | null

  constructor(
    message: string,
    status: number | null = null,
  ) {
    super(message)

    this.name = 'TechnicalAnalysisApiError'
    this.status = status
  }
}


// ============================================================
// Shared runtime validation helpers
// ============================================================


// Tinitiyak na supported enum value ang natanggap na string.
function isOneOf<T extends string>(
  value: unknown,
  options: readonly T[],
): value is T {
  return (
    typeof value === 'string' &&
    (options as readonly string[]).includes(value)
  )
}


// Tinitiyak na valid at nonnegative integer ang count.
function isCount(
  value: unknown,
): value is number {
  return (
    typeof value === 'number' &&
    Number.isSafeInteger(value) &&
    value >= 0
  )
}


// Tinitiyak na positive integer ang financial identifier.
function isPositiveInteger(
  value: unknown,
): value is number {
  return (
    isCount(value) &&
    value > 0
  )
}


// Tinitiyak na valid ang numerical indicator period.
function isPeriod(
  value: unknown,
  maximum = 500,
): value is number {
  return (
    isCount(value) &&
    value >= 2 &&
    value <= maximum
  )
}


// Tumatanggap lamang ng finite numerical value o null.
function isNullableNumber(
  value: unknown,
): value is number | null {
  return (
    value === null ||
    (
      typeof value === 'number' &&
      Number.isFinite(value)
    )
  )
}


// Tinitiyak na UTC ISO timestamp ang backend response.
function isUtcTimestamp(
  value: unknown,
): value is string {
  return (
    isAwareTimestamp(value) &&
    value.endsWith('Z')
  )
}


// Tumatanggap ng optional UTC timestamp.
function isNullableTimestamp(
  value: unknown,
): value is string | null {
  return (
    value === null ||
    isUtcTimestamp(value)
  )
}


// Tinitiyak na valid positive Decimal string ang structural price.
function isPrice(
  value: unknown,
): value is string {
  return (
    typeof value === 'string' &&
    /^\d+(\.\d+)?([eE][+-]?\d+)?$/.test(value) &&
    Number.isFinite(Number(value)) &&
    Number(value) > 0
  )
}


// Tinitiyak na valid SHA-256 hexadecimal fingerprint.
function isFingerprint(
  value: unknown,
): value is string {
  return (
    typeof value === 'string' &&
    /^[0-9a-f]{64}$/.test(value)
  )
}


// ============================================================
// Metadata validation
// ============================================================


// Vina-validate ang isang data quality warning.
function isQualityWarning(
  value: unknown,
): value is QualityWarning {
  return (
    isRecord(value) &&
    isOneOf(value.code, WARNING_CODES) &&
    typeof value.message === 'string' &&
    value.message.length > 0 &&
    isNullableTimestamp(value.affected_start) &&
    isNullableTimestamp(value.affected_end)
  )
}


// Vina-validate ang collection ng data quality warnings.
function isWarningList(
  value: unknown,
): value is QualityWarning[] {
  return (
    Array.isArray(value) &&
    value.every(isQualityWarning)
  )
}


// Vina-validate ang calculation at warm-up metadata.
function isCalculationMetadata(
  value: unknown,
): value is CalculationMetadata {
  return (
    isRecord(value) &&
    isNullableTimestamp(value.calculation_start) &&
    isUtcTimestamp(value.output_start) &&
    isUtcTimestamp(value.output_end) &&
    Date.parse(value.output_start) <
      Date.parse(value.output_end) &&
    isCount(value.warmup_requested) &&
    isCount(value.warmup_used) &&
    value.warmup_used <= value.warmup_requested &&
    isCount(value.input_candle_count) &&
    value.input_candle_count <= MAX_INPUT_CANDLES &&
    typeof value.calculation_version === 'string'
  )
}


// ============================================================
// Numerical indicator validation
// ============================================================


// Vina-validate ang single-value indicator point.
function isIndicatorPoint(
  value: unknown,
): value is IndicatorPoint {
  return (
    isRecord(value) &&
    isUtcTimestamp(value.open_time) &&
    isUtcTimestamp(value.available_at) &&
    Date.parse(value.available_at) >
      Date.parse(value.open_time) &&
    isNullableNumber(value.value)
  )
}


// Vina-validate ang tatlong MACD numerical values.
function isMACDPoint(
  value: unknown,
): value is MACDPoint {
  return (
    isRecord(value) &&
    isUtcTimestamp(value.open_time) &&
    isUtcTimestamp(value.available_at) &&
    Date.parse(value.available_at) >
      Date.parse(value.open_time) &&
    isNullableNumber(value.macd) &&
    isNullableNumber(value.signal) &&
    isNullableNumber(value.histogram)
  )
}


// Tinitiyak na chronological at unique ang indicator points.
function hasOrderedPoints(
  points: Array<{ open_time: string }>,
): boolean {
  return points.every(
    (point, index) =>
      index === 0 ||
      Date.parse(point.open_time) >
        Date.parse(points[index - 1].open_time),
  )
}


// Gumagawa ng deterministic indicator ID mula sa request config.
export function getIndicatorId(
  indicator: IndicatorRequest,
): string {
  if (indicator.type === 'macd') {
    return [
      'macd',
      indicator.fast_period,
      indicator.slow_period,
      indicator.signal_period,
    ].join('_')
  }

  return `${indicator.type}_${indicator.period}`
}


// Vina-validate ang buong numerical indicator result.
function isIndicatorResult(
  value: unknown,
): value is NumericalIndicatorResult {
  if (
    !isRecord(value) ||
    typeof value.indicator_id !== 'string' ||
    !isOneOf(value.availability, AVAILABILITY) ||
    !isCalculationMetadata(value.metadata) ||
    !isWarningList(value.warnings) ||
    !isRecord(value.parameters) ||
    !Array.isArray(value.points) ||
    value.points.length > MAX_OUTPUT_CANDLES
  ) {
    return false
  }

  const params = value.parameters

  // Magkaiba ang configuration at points ng MACD.
  if (value.type === 'macd') {
    return (
      isPeriod(params.fast_period) &&
      isPeriod(params.slow_period) &&
      isPeriod(params.signal_period, 200) &&
      params.fast_period < params.slow_period &&
      value.indicator_id ===
        `macd_${params.fast_period}_${params.slow_period}_${params.signal_period}` &&
      value.points.every(isMACDPoint) &&
      hasOrderedPoints(value.points)
    )
  }

  return (
    isOneOf(value.type, SINGLE_INDICATORS) &&
    isPeriod(params.period) &&
    value.indicator_id ===
      `${value.type}_${params.period}` &&
    value.points.every(isIndicatorPoint) &&
    hasOrderedPoints(value.points)
  )
}


// ============================================================
// Market structure validation
// ============================================================


// Vina-validate ang confirmed historical swing event.
function isSwingEvent(
  value: unknown,
): value is SwingEvent {
  return (
    isRecord(value) &&
    isOneOf(value.type, SWING_TYPES) &&
    isOneOf(
      value.classification,
      SWING_CLASSIFICATIONS,
    ) &&
    isPrice(value.price) &&
    isUtcTimestamp(value.pivot_open_time) &&
    isUtcTimestamp(value.confirmation_open_time) &&
    isUtcTimestamp(value.available_at) &&
    Date.parse(value.pivot_open_time) <
      Date.parse(value.confirmation_open_time) &&
    Date.parse(value.confirmation_open_time) <
      Date.parse(value.available_at)
  )
}


// Vina-validate ang candidate support o resistance level.
function isCandidateLevel(
  value: unknown,
): value is CandidateLevel {
  return (
    isRecord(value) &&
    isOneOf(value.type, LEVEL_TYPES) &&
    isPrice(value.price) &&
    isUtcTimestamp(value.source_pivot_open_time) &&
    isUtcTimestamp(value.available_at) &&
    Date.parse(value.source_pivot_open_time) <
      Date.parse(value.available_at)
  )
}


// Vina-validate ang buong market structure response.
function isMarketStructure(
  value: unknown,
): value is MarketStructureResult {
  if (
    !isRecord(value) ||
    !isOneOf(value.availability, AVAILABILITY) ||
    !isCalculationMetadata(value.metadata) ||
    !isWarningList(value.warnings) ||
    !Array.isArray(value.events) ||
    !value.events.every(isSwingEvent) ||
    !Array.isArray(value.candidate_levels) ||
    !value.candidate_levels.every(isCandidateLevel) ||
    !isRecord(value.state)
  ) {
    return false
  }

  const state = value.state

  return (
    isOneOf(state.trend, STRUCTURE_DIRECTIONS) &&
    isUtcTimestamp(state.as_of) &&
    (
      state.latest_high_classification === null ||
      isOneOf(
        state.latest_high_classification,
        SWING_CLASSIFICATIONS,
      )
    ) &&
    (
      state.latest_low_classification === null ||
      isOneOf(
        state.latest_low_classification,
        SWING_CLASSIFICATIONS,
      )
    ) &&
    (
      state.latest_swing_high === null ||
      isSwingEvent(state.latest_swing_high)
    ) &&
    (
      state.latest_swing_low === null ||
      isSwingEvent(state.latest_swing_low)
    )
  )
}


// ============================================================
// Provenance validation
// ============================================================


// Vina-validate ang candle counts at dataset identity.
function isProvenance(
  value: unknown,
): value is AnalysisProvenance {
  if (
    !isRecord(value) ||
    !isFingerprint(value.input_fingerprint) ||
    !isFingerprint(value.output_fingerprint) ||
    typeof value.fingerprint_version !== 'string' ||
    typeof value.calculation_version !== 'string' ||
    !isCount(value.input_candle_count) ||
    !isCount(value.warmup_candle_count) ||
    !isCount(value.output_candle_count) ||
    value.input_candle_count > MAX_INPUT_CANDLES ||
    value.warmup_candle_count > MAX_WARMUP_CANDLES ||
    value.output_candle_count > MAX_OUTPUT_CANDLES ||
    value.input_candle_count !==
      value.warmup_candle_count + value.output_candle_count ||
    !isNullableTimestamp(value.first_input_open_time) ||
    !isNullableTimestamp(value.last_input_open_time) ||
    !isUtcTimestamp(value.computed_at) ||
    value.snapshot_mode !== 'repeatable_read' ||
    value.revision_policy !== 'latest_canonical'
  ) {
    return false
  }

  // Walang first at last timestamps kapag empty ang dataset.
  if (value.input_candle_count === 0) {
    return (
      value.first_input_open_time === null &&
      value.last_input_open_time === null
    )
  }

  return (
    value.first_input_open_time !== null &&
    value.last_input_open_time !== null &&
    Date.parse(value.first_input_open_time) <=
      Date.parse(value.last_input_open_time)
  )
}


// ============================================================
// Complete API response validation
// ============================================================


// Vina-validate ang buong JSON response bago ibigay sa React.
function isAnalysisResponse(
  value: unknown,
): value is TechnicalAnalysisResponse {
  if (
    !isRecord(value) ||
    !isPositiveInteger(value.series_id) ||
    !isSeriesMetadata(value.series) ||
    value.series.id !== value.series_id ||
    typeof value.timeframe !== 'string' ||
    !isTimeframe(value.timeframe) ||
    !isRecord(value.analysis_range) ||
    !Array.isArray(value.indicators) ||
    value.indicators.length > MAX_INDICATORS ||
    !value.indicators.every(isIndicatorResult) ||
    !isRecord(value.data_quality) ||
    !isOneOf(
      value.data_quality.availability,
      AVAILABILITY,
    ) ||
    !isWarningList(value.data_quality.warnings) ||
    typeof value.calculation_version !== 'string' ||
    !isProvenance(value.provenance) ||
    value.calculation_version !==
      value.provenance.calculation_version
  ) {
    return false
  }

  const range = value.analysis_range

  if (
    !isUtcTimestamp(range.start) ||
    !isUtcTimestamp(range.end) ||
    !isUtcTimestamp(range.as_of) ||
    Date.parse(range.start) >= Date.parse(range.end) ||
    Date.parse(range.as_of) < Date.parse(range.start) ||
    Date.parse(range.as_of) > Date.parse(range.end)
  ) {
    return false
  }

  return (
    value.market_structure === null ||
    isMarketStructure(value.market_structure)
  )
}


// Tinitiyak na ang response ay tumutugma sa ginawang request.
function matchesRequest(
  response: TechnicalAnalysisResponse,
  request: TechnicalAnalysisRequest,
): boolean {
  if (
    response.series_id !== request.series_id ||
    response.timeframe !== request.timeframe ||
    Date.parse(response.analysis_range.start) !==
      Date.parse(request.start) ||
    Date.parse(response.analysis_range.end) !==
      Date.parse(request.end) ||
    (response.market_structure !== null) !==
      request.market_structure ||
    response.indicators.length !==
      request.indicators.length
  ) {
    return false
  }

  const expectedIds = request.indicators.map(
    getIndicatorId,
  )

  const start = Date.parse(
    response.analysis_range.start,
  )

  const end = Date.parse(
    response.analysis_range.end,
  )

  const cutoff = Date.parse(
    response.analysis_range.as_of,
  )

  const outputCount =
    response.provenance.output_candle_count

  const indicatorsMatch = response.indicators.every(
    (indicator, index) =>
      indicator.indicator_id === expectedIds[index] &&
      indicator.points.length === outputCount &&
      indicator.points.every(
        (point) =>
          Date.parse(point.open_time) >= start &&
          Date.parse(point.open_time) < end &&
          Date.parse(point.available_at) <= cutoff,
      ),
  )

  if (!indicatorsMatch) {
    return false
  }

  const structure = response.market_structure

  if (structure !== null) {
    const latestSwings = [
      structure.state.latest_swing_high,
      structure.state.latest_swing_low,
    ]

    return (
      Date.parse(structure.state.as_of) === cutoff &&
      structure.events.every(
        (event) =>
          Date.parse(event.pivot_open_time) >= start &&
          Date.parse(event.pivot_open_time) < end &&
          Date.parse(event.available_at) <= cutoff,
      ) &&
      structure.candidate_levels.every(
        (level) =>
          Date.parse(level.available_at) <= cutoff,
      ) &&
      latestSwings.every(
        (swing) =>
          swing === null ||
          Date.parse(swing.available_at) <= cutoff,
      )
    )
  }

  return true
}


// ============================================================
// HTTP client
// ============================================================


// Gumagawa ng safe user-facing message mula sa HTTP status.
function getHttpError(
  status: number,
): TechnicalAnalysisApiError {
  if (status === 404) {
    return new TechnicalAnalysisApiError(
      'Market data series not found.',
      status,
    )
  }

  if (status === 422) {
    return new TechnicalAnalysisApiError(
      'Invalid analysis request or candle limit exceeded.',
      status,
    )
  }

  if (status === 503) {
    return new TechnicalAnalysisApiError(
      'The market data database is unavailable.',
      status,
    )
  }

  if (status === 500) {
    return new TechnicalAnalysisApiError(
      'The technical analysis calculation failed.',
      status,
    )
  }

  return new TechnicalAnalysisApiError(
    `Technical analysis request failed (HTTP ${status}).`,
    status,
  )
}


// Nagre-request ng calculated technical analysis mula sa backend.
export async function fetchTechnicalAnalysis(
  request: TechnicalAnalysisRequest,
  signal?: AbortSignal,
): Promise<TechnicalAnalysisResponse> {
  const base = API_BASE_URL.replace(/\/+$/, '')

  const url = `${base}${API_PATH}`

  let response: Response

  try {
    response = await fetch(url, {
      method: 'POST',
      headers: {
        Accept: 'application/json',
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(request),
      signal,
      cache: 'no-store',
    })
  } catch (error) {
    // Huwag ituring na backend failure ang cancelled request.
    if (signal?.aborted) {
      throw error
    }

    throw new TechnicalAnalysisApiError(
      'Cannot connect to the MarketLens backend.',
    )
  }

  if (!response.ok) {
    throw getHttpError(response.status)
  }

  let data: unknown

  try {
    data = await response.json()
  } catch (error) {
    if (signal?.aborted) {
      throw error
    }

    throw new TechnicalAnalysisApiError(
      'Technical analysis API returned invalid JSON.',
    )
  }

  // Huwag pagkatiwalaan ang JSON nang walang runtime validation.
  if (!isAnalysisResponse(data)) {
    throw new TechnicalAnalysisApiError(
      'Technical analysis API returned an invalid response.',
    )
  }

  // Pigilan ang maling financial identity o analysis configuration.
  if (!matchesRequest(data, request)) {
    throw new TechnicalAnalysisApiError(
      'The analysis response does not match the requested analysis.',
    )
  }

  return data
}