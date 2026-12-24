import type {
  IndicatorRequest,
} from '../types/technicalAnalysis'

export type IndicatorKey =
  | 'sma'
  | 'ema'
  | 'rsi'
  | 'macd'
  | 'atr'

export type IndicatorSelectionKey =
  | IndicatorKey
  | 'marketStructure'

export type IndicatorSelection = Record<
  IndicatorSelectionKey,
  boolean
>

interface IndicatorOption {
  key: IndicatorKey
  label: string
  color: string
  request: IndicatorRequest
}

// Mga approved default indicator configurations.
export const INDICATOR_OPTIONS: IndicatorOption[] = [
  {
    key: 'sma',
    label: 'SMA 20',
    color: '#f59e0b',
    request: {
      type: 'sma',
      period: 20,
    },
  },
  {
    key: 'ema',
    label: 'EMA 20',
    color: '#38bdf8',
    request: {
      type: 'ema',
      period: 20,
    },
  },
  {
    key: 'rsi',
    label: 'RSI 14',
    color: '#a78bfa',
    request: {
      type: 'rsi',
      period: 14,
    },
  },
  {
    key: 'macd',
    label: 'MACD 12, 26, 9',
    color: '#36b8a6',
    request: {
      type: 'macd',
      fast_period: 12,
      slow_period: 26,
      signal_period: 9,
    },
  },
  {
    key: 'atr',
    label: 'ATR 14',
    color: '#f59e0b',
    request: {
      type: 'atr',
      period: 14,
    },
  },
]

// Default selection kapag unang binuksan ang dashboard.
export const DEFAULT_INDICATOR_SELECTION:
  IndicatorSelection = {
    sma: false,
    ema: true,
    rsi: false,
    macd: false,
    atr: false,
    marketStructure: false,
  }

// Binubuo ang API requests para lamang sa enabled indicators.
export function buildIndicatorRequests(
  selection: IndicatorSelection,
): IndicatorRequest[] {
  return INDICATOR_OPTIONS
    .filter((option) => selection[option.key])
    .map((option) => option.request)
}