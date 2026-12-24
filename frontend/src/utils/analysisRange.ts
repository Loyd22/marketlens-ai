import type {
  HistoricalCandle,
  Timeframe,
} from '../types/marketData'

export const MAX_ANALYSIS_CANDLES = 2000

const TIMEFRAME_DURATION_MS: Record<Timeframe, number> = {
  M1: 60_000,
  M5: 300_000,
  M15: 900_000,
  H1: 3_600_000,
  H4: 14_400_000,
  D1: 86_400_000,
}

export interface SelectedAnalysisRange {
  start: string
  end: string
  candles: HistoricalCandle[]
}

// Kinukuha ang haba ng timeframe sa milliseconds.
export function getTimeframeDurationMs(
  timeframe: Timeframe,
): number {
  return TIMEFRAME_DURATION_MS[timeframe]
}

// Pinipili at vina-validate ang candles na gagamitin sa analysis.
export function buildAnalysisRange(
  candles: HistoricalCandle[],
  timeframe: Timeframe,
): SelectedAnalysisRange | null {
  if (candles.length === 0) {
    return null
  }

  const selectedCandles = candles.slice(-MAX_ANALYSIS_CANDLES)
  const duration = getTimeframeDurationMs(timeframe)

  let previousTime = -Infinity

  for (const candle of selectedCandles) {
    const timestamp = Date.parse(candle.open_time)

    const isWholeSecondUtc =
      /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.0{1,6})?Z$/.test(
        candle.open_time,
      )

    if (
      !isWholeSecondUtc ||
      !Number.isSafeInteger(timestamp) ||
      timestamp % duration !== 0
    ) {
      throw new Error('Invalid candle timestamp for analysis.')
    }

    if (timestamp <= previousTime) {
      throw new Error('Analysis candles must be strictly ordered.')
    }

    if (!candle.is_complete) {
      throw new Error('Incomplete candles cannot be analyzed.')
    }

    previousTime = timestamp
  }

  const firstCandle = selectedCandles[0]
  const lastCandle = selectedCandles[selectedCandles.length - 1]

  return {
    start: new Date(firstCandle.open_time).toISOString(),

    end: new Date(
      Date.parse(lastCandle.open_time) + duration,
    ).toISOString(),

    candles: selectedCandles,
  }
}