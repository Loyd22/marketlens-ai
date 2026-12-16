
import type { Timeframe } from '../types/marketData'

export type FreshnessState =
  | 'within_window'
  | 'delayed'
  | 'unknown'

export interface FreshnessResult {
  state: FreshnessState
  session: 'open' | 'closed' | 'unknown'
  explanation: string
}

const NEW_YORK_ZONE = 'America/New_York'

// Tagal ng bawat supported candle sa minuto.
const TIMEFRAME_MINUTES: Record<Timeframe, number> = {
  M1: 1,
  M5: 5,
  M15: 15,
  H1: 60,
  H4: 240,
  D1: 1440,
}

// Conservative research-only tolerance, hindi provider SLA.
const GRACE_MINUTES: Record<Timeframe, number> = {
  M1: 20,
  M5: 25,
  M15: 35,
  H1: 60,
  H4: 120,
  D1: 240,
}

const nyFormatter = new Intl.DateTimeFormat('en-US', {
  timeZone: NEW_YORK_ZONE,
  weekday: 'short',
  hour: '2-digit',
  hourCycle: 'h23',
})

// Kinukuha ang weekday at hour sa New York kahit nasa Pilipinas ang PC.
function getNewYorkParts(date: Date): {
  day: string
  hour: number
} {
  const parts = nyFormatter.formatToParts(date)
  const day = parts.find((part) => part.type === 'weekday')?.value
  const hour = parts.find((part) => part.type === 'hour')?.value

  if (!day || hour === undefined) {
    throw new Error('Cannot determine market session.')
  }

  return { day, hour: Number(hour) }
}

// Sinusuri ang regular Dukascopy gold session sa New York time.
// Sunday 18:00 hanggang Friday 17:00, may daily 17:00–18:00 break.
function isRegularGoldSession(date: Date): boolean {
  const { day, hour } = getNewYorkParts(date)

  if (day === 'Sat') return false
  if (day === 'Sun') return hour >= 18
  if (day === 'Fri') return hour < 17

  return hour < 17 || hour >= 18
}

// Binibilang ang trading minutes, hindi weekend at daily-break minutes.
// Hanggang walong araw lang ang detailed scan para bounded ang computation.
function countTradingMinutes(
  start: number,
  end: number,
  limit: number,
): number {
  let count = 0

  // Limang minuto kada hakbang para bounded ang browser computation.
  for (let current = start; current < end; current += 300_000) {
    const next = Math.min(current + 300_000, end)
    const midpoint = new Date(current + (next - current) / 2)

    if (isRegularGoldSession(midpoint)) {
      count += (next - current) / 60_000

      if (count > limit) return count
    }
  }

  return count
}

// Kinakalkula ang estimated freshness ng complete historical candles.
// Hindi ito coverage audit at hindi rin real-time price verification.
export function evaluateMarketFreshness(
  latestOpenTime: string | null,
  timeframe: Timeframe,
  source: string | null,
  now: Date = new Date(),
): FreshnessResult {
  const unknown = (explanation: string): FreshnessResult => ({
    state: 'unknown',
    session: 'unknown',
    explanation,
  })

  // Huwag gumamit ng Dukascopy session rule sa ibang provider.
  if (!source?.toLowerCase().includes('dukascopy')) {
    return unknown('No verified session rule for this data source.')
  }

  if (!Number.isFinite(now.getTime())) {
    return unknown('Current clock is invalid.')
  }

  // D1 requires a separate provider-specific settlement calendar.
  if (timeframe === 'D1') {
    return unknown('Daily-candle freshness requires separate validation.')
  }

  if (!latestOpenTime) {
    return unknown('No stored candle is available.')
  }

  const latest = Date.parse(latestOpenTime)

  if (!Number.isFinite(latest) || latest > now.getTime()) {
    return unknown('The latest candle timestamp is invalid.')
  }

  const session = isRegularGoldSession(now) ? 'open' : 'closed'
  const expectedMinutes =
    TIMEFRAME_MINUTES[timeframe] + GRACE_MINUTES[timeframe]

  // Kung sobrang luma na, delayed na ito kahit hindi i-scan ang lahat.
  const maxDetailedAge = 8 * 24 * 60 * 60 * 1000

  if (now.getTime() - latest > maxDetailedAge) {
    return {
      state: 'delayed',
      session,
      explanation: 'Stored candles are older than the expected research window.',
    }
  }

  const tradingMinutes = countTradingMinutes(
    latest,
    now.getTime(),
    expectedMinutes,
  )

  if (tradingMinutes > expectedMinutes) {
    return {
      state: 'delayed',
      session,
      explanation: 'The latest stored candle is behind the expected update window.',
    }
  }

  return {
    state: 'within_window',
    session,
    explanation: session === 'closed'
      ? 'No new regular-session candles are expected during this closure.'
      : 'Latest stored candle is within the estimated update window.',
  }
}
