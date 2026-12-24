import type {
  HistogramData,
  LineData,
  UTCTimestamp,
  WhitespaceData,
} from 'lightweight-charts'

import type { TechnicalAnalysisResponse } from '../types/technicalAnalysis'
import type { ChartCandle } from './chartCandles'

type IndicatorLinePoint =
  | LineData<UTCTimestamp>
  | WhitespaceData<UTCTimestamp>

export type IndicatorHistogramPoint =
  | HistogramData<UTCTimestamp>
  | WhitespaceData<UTCTimestamp>

interface SingleIndicatorPane {
  type: 'rsi' | 'atr'
  id: string
  title: string
  data: IndicatorLinePoint[]
}

interface MACDIndicatorPane {
  type: 'macd'
  id: string
  title: string
  macd: IndicatorLinePoint[]
  signal: IndicatorLinePoint[]
  histogram: IndicatorHistogramPoint[]
}

export type IndicatorPane = SingleIndicatorPane | MACDIndicatorPane

// Vina-validate ang timestamps bago gamitin sa magkakasabay na chart panes.
function getIndicatorTimes(
  points: { open_time: string }[],
  candleTimes: Set<number>,
): UTCTimestamp[] {
  let previousTime = -Infinity

  return points.map((point) => {
    const time = Date.parse(point.open_time) / 1000

    if (
      !Number.isSafeInteger(time) ||
      !candleTimes.has(time) ||
      time <= previousTime
    ) {
      throw new Error('Indicator timestamps do not match chart candles.')
    }

    previousTime = time
    return time as UTCTimestamp
  })
}

// Pinapanatili ang null bilang whitespace at sinusuri ang numerical values.
function toIndicatorPoint(
  time: UTCTimestamp,
  value: number | null,
  minimum = -Infinity,
  maximum = Infinity,
): IndicatorLinePoint {
  if (value === null) {
    return { time }
  }

  if (!Number.isFinite(value) || value < minimum || value > maximum) {
    throw new Error('Invalid indicator pane value.')
  }

  return { time, value }
}

// Tinitiyak na may numerical value bago magpakita ng pane.
function hasValues(data: IndicatorLinePoint[]): boolean {
  return data.some((point) => 'value' in point)
}

// Kino-convert ang verified backend RSI, MACD, at ATR sa native pane data.
export function buildIndicatorPanes(
  analysis: TechnicalAnalysisResponse,
  candles: ChartCandle[],
): IndicatorPane[] {
  const candleTimes = new Set<number>(candles.map((candle) => candle.time))
  const paneIds = new Set<string>()
  const panes: IndicatorPane[] = []

  for (const indicator of analysis.indicators) {
    if (indicator.type === 'sma' || indicator.type === 'ema') {
      continue
    }

    const id = indicator.indicator_id
    if (paneIds.has(id)) {
      throw new Error('Duplicate indicator pane.')
    }
    paneIds.add(id)

    const times = getIndicatorTimes(indicator.points, candleTimes)

    if (indicator.type === 'macd') {
      const macd = indicator.points.map((point, index) =>
        toIndicatorPoint(times[index], point.macd),
      )
      const signal = indicator.points.map((point, index) =>
        toIndicatorPoint(times[index], point.signal),
      )
      const histogram: IndicatorHistogramPoint[] = indicator.points.map(
        (point, index) => {
          const data = toIndicatorPoint(times[index], point.histogram)
          return 'value' in data
            ? { ...data, color: data.value >= 0 ? '#36b8a6' : '#e06b75' }
            : data
        },
      )

      if (hasValues(macd) || hasValues(signal) || hasValues(histogram)) {
        const { fast_period, slow_period, signal_period } = indicator.parameters
        panes.push({
          type: 'macd',
          id,
          title: `MACD (${fast_period}, ${slow_period}, ${signal_period})`,
          macd,
          signal,
          histogram,
        })
      }
    } else {
      const type = indicator.type
      const data = indicator.points.map((point, index) =>
        toIndicatorPoint(
          times[index],
          point.value,
          0,
          type === 'rsi' ? 100 : Infinity,
        ),
      )

      if (hasValues(data)) {
        panes.push({
          type,
          id,
          title: `${type.toUpperCase()} ${indicator.parameters.period}`,
          data,
        })
      }
    }
  }

  return panes
}
