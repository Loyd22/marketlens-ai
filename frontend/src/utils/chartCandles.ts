
/** Convert validated API candles into TradingView display-only data. */

import type {
  CandlestickData,
  UTCTimestamp,
} from 'lightweight-charts'

import type { HistoricalCandle } from '../types/marketData'

export type ChartCandle = CandlestickData<UTCTimestamp>

// Convert a decimal string to a finite positive chart price.
function toChartPrice(value: string): number {
  const price = Number(value)

  if (!Number.isFinite(price) || price <= 0) {
    throw new Error('Invalid historical candle price')
  }

  return price
}

// Convert UTC ISO timestamps to Lightweight Charts Unix seconds.
function toChartTime(value: string): UTCTimestamp {
  // Our backend returns timezone-aware UTC ISO timestamps.
  if (!value.endsWith('Z')) {
    throw new Error('Historical candle timestamp must be UTC')
  }

  const milliseconds = Date.parse(value)

  if (!Number.isFinite(milliseconds) || milliseconds % 1000 !== 0) {
    throw new Error('Invalid historical candle timestamp')
  }

  const seconds = milliseconds / 1000

  if (!Number.isSafeInteger(seconds)) {
    throw new Error('Historical candle timestamp is out of range')
  }

  return seconds as UTCTimestamp
}

// Validate each display candle without changing stored financial values.
function convertCandle(candle: HistoricalCandle): ChartCandle {
  if (!candle.is_complete) {
    throw new Error('Incomplete candle cannot be displayed')
  }

  const open = toChartPrice(candle.open)
  const high = toChartPrice(candle.high)
  const low = toChartPrice(candle.low)
  const close = toChartPrice(candle.close)

  // Prevent malformed OHLC relationships from reaching the chart.
  if (
    high < Math.max(open, low, close) ||
    low > Math.min(open, high, close)
  ) {
    throw new Error('Invalid historical OHLC relationships')
  }

  return {
    time: toChartTime(candle.open_time),
    open,
    high,
    low,
    close,
  }
}

// Preserve chronological order and reject duplicate candle timestamps.
export function toChartCandles(
  candles: HistoricalCandle[],
): ChartCandle[] {
  const converted = candles.map(convertCandle)

  for (let index = 1; index < converted.length; index += 1) {
    if (converted[index].time <= converted[index - 1].time) {
      throw new Error(
        'Historical candles must have unique ascending timestamps',
      )
    }
  }

  return converted
}
