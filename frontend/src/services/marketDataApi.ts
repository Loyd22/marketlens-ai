/** HTTP client for the read-only MarketLens market-data API. */

import type {
  CandlePageResponse,
  CandleQuery,
  HistoricalCandle,
  SeriesMetadata,
  Timeframe,
} from '../types/marketData'

const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000'

const API_PATH = '/api/v1/market-data'

const TIMEFRAMES = ['M1', 'M5', 'M15', 'H1', 'H4', 'D1']
const QUOTE_TYPES = ['bid', 'ask', 'mid']

// Represent API failures with an optional HTTP status code.
export class MarketDataApiError extends Error {
  readonly status: number | null

  // Initialize the API error message and HTTP status.
  constructor(message: string, status: number | null = null) {
    super(message)
    this.name = 'MarketDataApiError'
    this.status = status
  }
}

// Check whether a JSON value can safely be inspected as an object.
export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

// Validate the decimal-string representation used by the backend.
function isDecimalString(value: unknown): value is string {
  return typeof value === 'string' && /^\d+(\.\d+)?$/.test(value)
}

// Require an ISO timestamp with an explicit timezone.
export function isAwareTimestamp(value: unknown): value is string {
  return (
    typeof value === 'string' &&
    /(?:Z|[+-]\d{2}:\d{2})$/.test(value) &&
    !Number.isNaN(Date.parse(value))
  )
}

// Reject malformed series identity responses before exposing them to React.
export function isSeriesMetadata(value: unknown): value is SeriesMetadata {
  return (
    isRecord(value) &&
    Number.isSafeInteger(value.id) &&
    (value.id as number) > 0 &&
    typeof value.instrument === 'string' &&
    value.instrument.length > 0 &&
    typeof value.source === 'string' &&
    value.source.length > 0 &&
    typeof value.feed === 'string' &&
    value.feed.length > 0 &&
    QUOTE_TYPES.includes(String(value.quote_type)) &&
    typeof value.price_unit === 'string' &&
    value.price_unit.length > 0
  )
}

// Vina-validate ang stored candle at actual revision metadata.
function isHistoricalCandle(
  value: unknown,
): value is HistoricalCandle {
  return (
    isRecord(value) &&
    isAwareTimestamp(value.open_time) &&
    isDecimalString(value.open) &&
    isDecimalString(value.high) &&
    isDecimalString(value.low) &&
    isDecimalString(value.close) &&
    (
      value.volume === null ||
      isDecimalString(value.volume)
    ) &&
    typeof value.is_complete === 'boolean' &&
    typeof value.revision_number === 'number' &&
    Number.isSafeInteger(value.revision_number) &&
    value.revision_number >= 1
  )
}

// Verify the shape of a complete candle page before returning typed data.
function isCandlePage(value: unknown): value is CandlePageResponse {
  if (!isRecord(value)) return false
  if (!isSeriesMetadata(value.series)) return false
  if (!TIMEFRAMES.includes(String(value.timeframe))) return false

  if (
    !Array.isArray(value.candles) ||
    !value.candles.every(isHistoricalCandle)
  ) {
    return false
  }

  if (!isRecord(value.pagination) || !isRecord(value.metadata)) {
    return false
  }

  const { pagination, metadata } = value

  return (
    typeof pagination.has_more === 'boolean' &&
    (
      pagination.next_before === null ||
      isAwareTimestamp(pagination.next_before)
    ) &&
    (pagination.has_more === (pagination.next_before !== null)) &&
    metadata.data_mode === 'historical' &&
    metadata.coverage_status === 'unverified' &&
    (
      metadata.latest_available_open_time === null ||
      isAwareTimestamp(metadata.latest_available_open_time)
    )
  )
}

// Execute a bounded JSON request and preserve network cancellation.
async function getJson(
  path: string,
  params: URLSearchParams,
  signal?: AbortSignal,
): Promise<unknown> {
  const base = API_BASE_URL.replace(/\/+$/, '')
  const url = `${base}${API_PATH}${path}?${params.toString()}`

  let response: Response

  try {
    response = await fetch(url, {
      method: 'GET',
      signal,
      headers: { Accept: 'application/json' },
      cache: 'no-store',
    })
  } catch (error) {
    // An aborted request should not appear as a backend failure.
    if (signal?.aborted) throw error

    throw new MarketDataApiError(
      'Cannot connect to the MarketLens backend.',
    )
  }

  if (!response.ok) {
    if (response.status === 404) {
      throw new MarketDataApiError(
        'Market data series not found.',
        404,
      )
    }

    if (response.status === 422) {
      throw new MarketDataApiError(
        'Invalid market data request.',
        422,
      )
    }

    if (response.status === 503) {
      throw new MarketDataApiError(
        'Market data database is unavailable.',
        503,
      )
    }

    throw new MarketDataApiError(
      `Market data request failed (HTTP ${response.status}).`,
      response.status,
    )
  }

  try {
    return await response.json() as unknown
  } catch {
    throw new MarketDataApiError(
      'Market data API returned invalid JSON.',
    )
  }
}

// Fetch active registered series without inventing a default identity.
export async function fetchMarketDataSeries(
  signal?: AbortSignal,
): Promise<SeriesMetadata[]> {
  const params = new URLSearchParams({ limit: '100' })
  const data = await getJson('/series', params, signal)

  if (!Array.isArray(data) || !data.every(isSeriesMetadata)) {
    throw new MarketDataApiError(
      'Market data API returned invalid series metadata.',
    )
  }

  return data
}

// Validate query parameters before constructing the HTTP request.
function buildCandleParams(query: CandleQuery): URLSearchParams {
  if (!Number.isSafeInteger(query.seriesId) || query.seriesId <= 0) {
    throw new MarketDataApiError('seriesId must be a positive integer.')
  }

  if (!TIMEFRAMES.includes(query.timeframe)) {
    throw new MarketDataApiError('Unsupported candle timeframe.')
  }

  const limit = query.limit ?? 200

  if (!Number.isInteger(limit) || limit < 1 || limit > 5000) {
    throw new MarketDataApiError('Candle limit must be between 1 and 5000.')
  }

  const params = new URLSearchParams({
    series_id: String(query.seriesId),
    timeframe: query.timeframe,
    limit: String(limit),
  })

  if (query.before !== undefined) {
    if (!isAwareTimestamp(query.before)) {
      throw new MarketDataApiError('Invalid before timestamp.')
    }
    params.set('before', query.before)
  }

  if (query.start !== undefined && query.end !== undefined) {
    if (
      !isAwareTimestamp(query.start) ||
      !isAwareTimestamp(query.end) ||
      Date.parse(query.start) >= Date.parse(query.end)
    ) {
      throw new MarketDataApiError('Invalid historical date range.')
    }

    params.set('start', query.start)
    params.set('end', query.end)
  }

  return params
}

// Fetch a page of historical candles for one series and timeframe.
export async function fetchMarketCandles(
  query: CandleQuery,
  signal?: AbortSignal,
): Promise<CandlePageResponse> {
  const params = buildCandleParams(query)
  const data = await getJson('/candles', params, signal)

  if (!isCandlePage(data)) {
    throw new MarketDataApiError(
      'Market data API returned an invalid candle response.',
    )
  }

  // Prevent accidental substitution of a different financial identity.
  if (
    data.series.id !== query.seriesId ||
    data.timeframe !== query.timeframe
  ) {
    throw new MarketDataApiError(
      'The candle response does not match the requested financial series.',
    )
  }

  return data
}

// Centralize timeframe validation for future UI selections.
export function isTimeframe(value: string): value is Timeframe {
  return TIMEFRAMES.includes(value)
}