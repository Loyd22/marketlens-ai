
/**
 * TypeScript contracts matching the Phase 5.2 FastAPI market-data API.
 * Keep financial prices as decimal strings to avoid precision loss.
 */

export type Timeframe = 'M1' | 'M5' | 'M15' | 'H1' | 'H4' | 'D1'

export type QuoteType = 'bid' | 'ask' | 'mid'

// Identify one instrument/provider/feed/quote combination.
export interface SeriesMetadata {
  id: number
  instrument: string
  source: string
  feed: string
  quote_type: QuoteType
  price_unit: string
}

// Preserve exact API financial values until chart visualization.
// Nagpe-preserve ng exact financial data at candle revision.
export interface HistoricalCandle {
  open_time: string
  open: string
  high: string
  low: string
  close: string
  volume: string | null
  is_complete: boolean
  revision_number: number
}

// Describe whether the user can request an older historical page.
export interface PaginationMetadata {
  has_more: boolean
  next_before: string | null
}

// Describe known historical availability without claiming completeness.
export interface HistoricalDataMetadata {
  data_mode: 'historical'
  latest_available_open_time: string | null
  coverage_status: 'unverified'
}

// Represent the complete HTTP candle response.
export interface CandlePageResponse {
  series: SeriesMetadata
  timeframe: Timeframe
  candles: HistoricalCandle[]
  pagination: PaginationMetadata
  metadata: HistoricalDataMetadata
}

// Support latest, older-history, and explicit-range queries.
export type CandleQuery =
  | {
      seriesId: number
      timeframe: Timeframe
      limit?: number
      before?: never
      start?: never
      end?: never
    }
  | {
      seriesId: number
      timeframe: Timeframe
      limit?: number
      before: string
      start?: never
      end?: never
    }
  | {
      seriesId: number
      timeframe: Timeframe
      limit?: number
      before?: never
      start: string
      end: string
    }
