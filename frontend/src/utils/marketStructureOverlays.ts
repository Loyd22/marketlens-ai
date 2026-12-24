import type {
  LineData,
  SeriesMarker,
  UTCTimestamp,
} from 'lightweight-charts'

import type {
  TechnicalAnalysisResponse,
} from '../types/technicalAnalysis'

import type { ChartCandle } from './chartCandles'

import {
  getTimeframeDurationMs,
} from './analysisRange'

type MarketStructure = NonNullable<
  TechnicalAnalysisResponse['market_structure']
>

type SwingEvent = MarketStructure['events'][number]

export interface MarketStructureLevel {
  title: string
  color: string
  data: LineData<UTCTimestamp>[]
}

export interface MarketStructureOverlays {
  markers: SeriesMarker<UTCTimestamp>[]
  levels: MarketStructureLevel[]
}

// Kino-convert ang timestamp sa Unix seconds para sa chart.
function toChartTime(
  value: string,
): UTCTimestamp {
  const seconds = Date.parse(value) / 1000

  if (!Number.isSafeInteger(seconds)) {
    throw new Error('Invalid market structure timestamp.')
  }

  return seconds as UTCTimestamp
}

// Vina-validate ang price bago ito ipakita sa chart.
function toChartPrice(value: string): number {
  const price = Number(value)

  if (!Number.isFinite(price) || price <= 0) {
    throw new Error('Invalid market structure price.')
  }

  return price
}

// Kinukuha ang maikling label ng confirmed swing point.
export function getSwingLabel(
  event: SwingEvent,
): string {
  switch (event.classification) {
    case 'hh':
      return 'HH'

    case 'hl':
      return 'HL'

    case 'lh':
      return 'LH'

    case 'll':
      return 'LL'

    case 'equal_high':
      return 'EH'

    case 'equal_low':
      return 'EL'

    case 'initial':
      return event.type === 'high'
        ? 'SH'
        : 'SL'
  }
}

// Kinukuha ang kulay batay sa swing classification.
function getSwingColor(event: SwingEvent): string {
  switch (event.classification) {
    case 'hh':
    case 'hl':
      return '#36b8a6'

    case 'lh':
    case 'll':
      return '#e06b75'

    default:
      return '#94a3b8'
  }
}

// Kino-convert ang verified market structure sa chart overlays.
export function buildMarketStructureOverlays(
  analysis: TechnicalAnalysisResponse,
  candles: ChartCandle[],
): MarketStructureOverlays {
  const structure = analysis.market_structure

  if (!structure) {
    return {
      markers: [],
      levels: [],
    }
  }

  const start = Date.parse(
    analysis.analysis_range.start,
  ) / 1000

  const end = Date.parse(
    analysis.analysis_range.end,
  ) / 1000

  const asOf = Date.parse(
    analysis.analysis_range.as_of,
  ) / 1000

  if (
    ![start, end, asOf].every(Number.isFinite)
  ) {
    throw new Error('Invalid market structure range.')
  }

  const duration =
    getTimeframeDurationMs(analysis.timeframe) / 1000

  // Pinipili lamang ang candles na sakop ng verified analysis.
  const eligibleCandles = candles.filter(
    (candle) =>
      candle.time >= start &&
      candle.time < end &&
      candle.time + duration <= asOf,
  )

  const eligibleTimes = new Set<number>(
    eligibleCandles.map((candle) => candle.time),
  )

  const markers: SeriesMarker<UTCTimestamp>[] = []
  const levels: MarketStructureLevel[] = []

  // Gumagawa ng markers para sa confirmed historical swing points.
  for (const event of structure.events) {
    const pivotTime = toChartTime(
      event.pivot_open_time,
    )

    const confirmationTime = toChartTime(
      event.confirmation_open_time,
    )

    const availableAt = toChartTime(
      event.available_at,
    )

    toChartPrice(event.price)

    if (
      confirmationTime < pivotTime ||
      availableAt !== confirmationTime + duration ||
      availableAt > asOf
    ) {
      throw new Error(
        'Invalid swing confirmation timing.',
      )
    }

    if (!eligibleTimes.has(pivotTime)) {
      throw new Error(
        'Swing point does not match verified chart candles.',
      )
    }

    markers.push({
      time: pivotTime,

      position:
        event.type === 'high'
          ? 'aboveBar'
          : 'belowBar',

      color: getSwingColor(event),
      shape: 'circle',
      text: getSwingLabel(event),
    })
  }

  // Kailangang chronological ang chart markers.
  markers.sort(
    (first, second) => first.time - second.time,
  )

  // Gumagawa ng candidate levels mula sa backend results.
 for (const level of selectRecentCandidateLevels(structure)) {
    const price = toChartPrice(level.price)

    const sourcePivot = toChartTime(
      level.source_pivot_open_time,
    )

    const availableAt = toChartTime(
      level.available_at,
    )

    if (
      availableAt < sourcePivot ||
      availableAt > asOf
    ) {
      throw new Error(
        'Invalid candidate level availability.',
      )
    }

    // Hindi ipinapakita ang level bago ito maging available.
    const data: LineData<UTCTimestamp>[] =
      eligibleCandles
        .filter(
          (candle) => candle.time >= availableAt,
        )
        .map((candle) => ({
          time: candle.time,
          value: price,
        }))

    if (data.length === 0) {
      continue
    }

    levels.push({
      title:
        level.type === 'support'
          ? 'Candidate support'
          : 'Candidate resistance',

      color:
        level.type === 'support'
          ? '#36b8a6'
          : '#e06b75',

      data,
    })
  }

  return {
    markers,
    levels,
  }
}

export const MAX_LEVELS_PER_TYPE = 3

// Pinipili ang pinakabagong support at resistance para sa display.
export function selectRecentCandidateLevels(
  structure: MarketStructure,
): MarketStructure['candidate_levels'] {
  const sorted = [...structure.candidate_levels].sort(
    (first, second) =>
      Date.parse(second.available_at) -
        Date.parse(first.available_at) ||
      Date.parse(second.source_pivot_open_time) -
        Date.parse(first.source_pivot_open_time),
  )

  const counts = {
    support: 0,
    resistance: 0,
  }

  return sorted.filter((level) => {
    if (counts[level.type] >= MAX_LEVELS_PER_TYPE) {
      return false
    }

    counts[level.type] += 1

    return true
  })
}