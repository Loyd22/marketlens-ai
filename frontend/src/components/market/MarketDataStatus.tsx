
import { useEffect, useState } from 'react'
import type {
  HistoricalDataMetadata,
  Timeframe,
} from '../../types/marketData'
import { evaluateMarketFreshness } from '../../utils/marketFreshness'

interface MarketDataStatusProps {
  timeframe: Timeframe
  source: string | null
  metadata: HistoricalDataMetadata | null
}

// Ginagawang readable ang UTC timestamp.
function formatTimestamp(value: string | null): string {
  if (!value) return 'Not available'

  const date = new Date(value)

  if (Number.isNaN(date.getTime())) {
    return 'Invalid timestamp'
  }

  return new Intl.DateTimeFormat('en-GB', {
    timeZone: 'UTC',
    year: 'numeric',
    month: 'short',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(date) + ' UTC'
}

// Ipinapakita ang latest candle, session at estimated freshness.
export function MarketDataStatus({
  timeframe,
  source,
  metadata,
}: MarketDataStatusProps) {
  const [now, setNow] = useState(() => new Date())

  // Nire-recompute ang freshness bawat minuto habang bukas ang dashboard.
  useEffect(() => {
    const timer = window.setInterval(() => {
      setNow(new Date())
    }, 60_000)

    return () => window.clearInterval(timer)
  }, [])

  const latest = metadata?.latest_available_open_time ?? null
  const result = evaluateMarketFreshness(
    latest,
    timeframe,
    source,
    now,
  )

  const freshnessLabel = {
    within_window: 'Within expected window',
    delayed: 'Delayed data',
    unknown: 'Unknown',
  }[result.state]

  const sessionLabel = {
    open: 'Regular session open',
    closed: 'Regular session closed',
    unknown: 'Session unknown',
  }[result.session]

  return (
    <section
      className="market-data-status"
      aria-label="Market data status"
    >
      <div className="market-data-status-heading">
        <strong>Market Data Status</strong>
        <span className="market-data-mode">Historical</span>
      </div>

      <div className="market-data-status-grid">
        <div>
          <span>Timeframe</span>
          <strong>{timeframe}</strong>
        </div>

        <div>
          <span>Latest stored candle</span>
          <strong>{formatTimestamp(latest)}</strong>
        </div>

        <div>
          <span>Estimated freshness</span>
          <strong className={`freshness-${result.state}`}>
            {freshnessLabel}
          </strong>
        </div>

        <div>
          <span>Market session</span>
          <strong>{sessionLabel}</strong>
        </div>

        <div>
          <span>Coverage verification</span>
          <strong>
            {metadata?.coverage_status === 'unverified'
              ? 'Unverified'
              : 'Not available'}
          </strong>
        </div>
      </div>

      <p className="market-data-disclaimer">
        {result.explanation}
        {' '}Historical research data only. Not a live quote.
        Market holidays and exceptional closures are not included
        in this estimate.
      </p>
    </section>
  )
}
