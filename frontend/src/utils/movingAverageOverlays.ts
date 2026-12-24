import type {
  LineData,
  UTCTimestamp,
  WhitespaceData,
} from 'lightweight-charts'

import type {
  TechnicalAnalysisResponse,
} from '../types/technicalAnalysis'

import type { ChartCandle } from './chartCandles'

export type MovingAveragePoint =
  | LineData<UTCTimestamp>
  | WhitespaceData<UTCTimestamp>

export interface MovingAverageOverlay {
  id: string
  title: string
  color: string
  data: MovingAveragePoint[]
}

const MOVING_AVERAGE_COLORS = {
  sma: '#f59e0b',
  ema: '#38bdf8',
}

// Kino-convert ang timestamp ng indicator sa Unix seconds.
function toIndicatorTime(
  value: string,
): UTCTimestamp {
  const seconds = Date.parse(value) / 1000

  if (!Number.isSafeInteger(seconds)) {
    throw new Error('Invalid indicator timestamp.')
  }

  return seconds as UTCTimestamp
}

// Kino-convert ang verified backend indicators sa chart overlays.
export function buildMovingAverageOverlays(
  analysis: TechnicalAnalysisResponse,
  candles: ChartCandle[],
): MovingAverageOverlay[] {
  const candleTimes = new Set<number>(
    candles.map((candle) => candle.time),
  )

  const overlays: MovingAverageOverlay[] = []

  for (const indicator of analysis.indicators) {
    // SMA at EMA lamang ang inilalagay sa main price chart.
    if (
      indicator.type !== 'sma' &&
      indicator.type !== 'ema'
    ) {
      continue
    }

    let previousTime = -Infinity

    const data: MovingAveragePoint[] = indicator.points.map(
      (point): MovingAveragePoint => {
        const time = toIndicatorTime(point.open_time)

        if (!candleTimes.has(time)) {
          throw new Error(
            'Moving average does not match chart candles.',
          )
        }

        if (time <= previousTime) {
          throw new Error(
            'Moving average timestamps must be strictly ordered.',
          )
        }

        previousTime = time

        // Walang value kapag kulang pa ang warm-up history.
        if (point.value === null) {
          return { time }
        }

        if (
          !Number.isFinite(point.value) ||
          point.value <= 0
        ) {
          throw new Error(
            'Invalid moving average value.',
          )
        }

        return {
          time,
          value: point.value,
        }
      },
    )

    // Hindi gumagawa ng line kapag walang valid na value.
    const hasValues = data.some(
      (point) => 'value' in point,
    )

    if (!hasValues) {
      continue
    }

    overlays.push({
      id: indicator.indicator_id,

      title: indicator.indicator_id
        .toUpperCase()
        .replace(/_/g, ' '),

      color: MOVING_AVERAGE_COLORS[indicator.type],

      data,
    })
  }

  return overlays
}