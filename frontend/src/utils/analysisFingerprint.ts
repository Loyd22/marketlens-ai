import type {
  HistoricalCandle,
  Timeframe,
} from '../types/marketData'

import type {
  TechnicalAnalysisResponse,
} from '../types/technicalAnalysis'

import { getTimeframeDurationMs } from './analysisRange'

const FINGERPRINT_VERSION = '1.0.0'

// Exception kapag hindi tugma ang chart at analysis data.
export class AnalysisDataMismatchError extends Error {
  constructor(message: string) {
    super(message)
    this.name = 'AnalysisDataMismatchError'
  }
}

// Ginagawang consistent ang decimal nang hindi gumagamit ng float.
function canonicalDecimal(value: string): string {
  if (!/^\d+(\.\d+)?$/.test(value)) {
    throw new AnalysisDataMismatchError(
      'Invalid candle decimal value.',
    )
  }

  const [integerPart, fractionalPart = ''] = value.split('.')

  const integer = integerPart.replace(/^0+(?=\d)/, '')
  const fraction = fractionalPart.replace(/0+$/, '')

  return fraction.length > 0
    ? `${integer}.${fraction}`
    : integer
}

// Ginagaya ang UTC timestamp format ng Python backend.
function canonicalTimestamp(value: string): string {
  const timestamp = Date.parse(value)

  if (
    !Number.isSafeInteger(timestamp) ||
    timestamp % 1000 !== 0 ||
    !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.0{1,6})?Z$/.test(
      value,
    )
  ) {
    throw new AnalysisDataMismatchError(
      'Invalid fingerprint timestamp.',
    )
  }

  return (
    new Date(timestamp).toISOString().slice(0, -1) +
    '000+00:00'
  )
}

// Sine-serialize ang candle gamit ang parehong key order ng backend.
function serializeCandle(candle: HistoricalCandle) {
  if (
    !Number.isSafeInteger(candle.revision_number) ||
    candle.revision_number < 1
  ) {
    throw new AnalysisDataMismatchError(
      'Invalid candle revision number.',
    )
  }

  return {
    close: canonicalDecimal(candle.close),
    high: canonicalDecimal(candle.high),
    is_complete: candle.is_complete,
    low: canonicalDecimal(candle.low),
    open: canonicalDecimal(candle.open),
    open_time: canonicalTimestamp(candle.open_time),
    revision_number: candle.revision_number,
  }
}

// Gumagawa ng SHA-256 fingerprint mula sa chart candles.
export async function buildOutputFingerprint(
  seriesId: number,
  timeframe: Timeframe,
  candles: HistoricalCandle[],
): Promise<string> {
  const payload = {
    candles: candles.map(serializeCandle),
    fingerprint_version: FINGERPRINT_VERSION,
    series_id: seriesId,
    timeframe,
  }

  const serialized = JSON.stringify(payload)

  if (!globalThis.crypto?.subtle) {
    throw new Error(
      'Secure fingerprint verification is unavailable.',
    )
  }

  const encoded = new TextEncoder().encode(serialized)

  const digest = await globalThis.crypto.subtle.digest(
    'SHA-256',
    encoded,
  )

  return Array.from(new Uint8Array(digest))
    .map((byte) => byte.toString(16).padStart(2, '0'))
    .join('')
}

// Vine-verify kung pareho ang output candles ng chart at backend.
export async function verifyAnalysisFingerprint(
  response: TechnicalAnalysisResponse,
  chartCandles: HistoricalCandle[],
): Promise<void> {
  if (
    response.provenance.fingerprint_version !==
    FINGERPRINT_VERSION
  ) {
    throw new AnalysisDataMismatchError(
      'Unsupported analysis fingerprint version.',
    )
  }

  const asOf = Date.parse(response.analysis_range.as_of)
  const start = Date.parse(response.analysis_range.start)
  const end = Date.parse(response.analysis_range.end)

  if (![asOf, start, end].every(Number.isFinite)) {
    throw new AnalysisDataMismatchError(
      'Invalid analysis timestamps.',
    )
  }

  const duration = getTimeframeDurationMs(response.timeframe)

  const eligibleCandles = chartCandles.filter((candle) => {
    const openTime = Date.parse(candle.open_time)

    return (
      candle.is_complete &&
      openTime >= start &&
      openTime < end &&
      openTime + duration <= asOf
    )
  })

  if (
    eligibleCandles.length !==
    response.provenance.output_candle_count
  ) {
    throw new AnalysisDataMismatchError(
      'Chart and analysis candle counts do not match.',
    )
  }

  const localFingerprint = await buildOutputFingerprint(
    response.series_id,
    response.timeframe,
    eligibleCandles,
  )

  if (
    localFingerprint !== response.provenance.output_fingerprint
  ) {
    throw new AnalysisDataMismatchError(
      'Market data has changed. Refresh the chart before analyzing again.',
    )
  }

  // Tinitiyak na nakapuwesto ang indicator sa tamang candle.
  for (const indicator of response.indicators) {
    if (indicator.points.length !== eligibleCandles.length) {
      throw new AnalysisDataMismatchError(
        'Indicator point count does not match chart candles.',
      )
    }

    for (let index = 0; index < indicator.points.length; index++) {
      const point = indicator.points[index]
      const candle = eligibleCandles[index]

      if (
        Date.parse(point.open_time) !==
        Date.parse(candle.open_time)
      ) {
        throw new AnalysisDataMismatchError(
          'Indicator timestamps do not match chart candles.',
        )
      }
    }
  }
}