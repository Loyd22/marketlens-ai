import type { EconomicTimestamp, Indicator, ObservationVersion } from '../types/economicContext'

export const MISSING = 'Not available'

// Ginagawang readable ang enum labels.
export function label(value: string): string {
  return value.replaceAll('_', ' ').replace(/^./, letter => letter.toUpperCase())
}

const INDICATOR_LABELS: Record<Indicator, string> = {
  cpi_mom: 'CPI (MoM)', cpi_yoy: 'CPI (YoY)',
  core_cpi_mom: 'Core CPI (MoM)', core_cpi_yoy: 'Core CPI (YoY)',
  nfp_change: 'Nonfarm payrolls change', fed_rate_lower: 'Fed rate lower bound',
  fed_rate_upper: 'Fed rate upper bound',
}

// Ipinapakita ang buong indicator name.
export function indicatorLabel(indicator: Indicator): string {
  return INDICATOR_LABELS[indicator]
}

// Pinapanatili ang source timestamp precision at Eastern date-only semantics.
export function formatEconomicTimestamp(value: EconomicTimestamp): string {
  switch (value.precision) {
    case 'unknown': return MISSING + ' (unknown precision)'
    case 'date_only': return value.date + ' (date only)'
    case 'minute': return new Date(value.at!).toISOString().slice(0, 16).replace('T', ' ') + ' UTC (minute)'
    case 'second': return new Date(value.at!).toISOString().slice(0, 19).replace('T', ' ') + ' UTC'
  }
}

// Ipinapakita ang stored UTC timestamp kasama ang source fractional seconds.
export function formatUtc(value: string | null): string {
  return value ? value.replace('T', ' ').replace(/(?:Z|\+00:00)$/, ' UTC') : MISSING
}

// Hindi kino-convert ang Decimal string sa JavaScript number.
export function formatObservation(value: ObservationVersion | null): string {
  return value ? value.value + (value.unit === 'percent' ? '%' : ' jobs') : MISSING
}

// Tinatanggap lamang ang ligtas na HTTP(S) links.
export function safeExternalUrl(value: string | null): string | null {
  if (!value) return null
  try {
    const url = new URL(value)
    return ['http:', 'https:'].includes(url.protocol) && !url.username && !url.password ? url.href : null
  } catch {
    return null
  }
}

// Kumukuha ng calendar date sa specified timezone.
function dateInZone(now: Date, timeZone: string): string {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone, year: 'numeric', month: '2-digit', day: '2-digit',
  }).formatToParts(now)
  return ['year', 'month', 'day'].map(type => parts.find(part => part.type === type)?.value).join('-')
}

// Gumagalaw ng calendar days nang hindi naaapektuhan ng DST.
function shiftDate(date: string, days: number): string {
  return new Date(Date.parse(date) + days * 86400000).toISOString().slice(0, 10)
}

// Default na 31-day window hanggang bukas, ayon sa napiling timezone.
export function defaultDateRange(timeZone: 'America/New_York' | 'UTC', now = new Date()) {
  const today = dateInZone(now, timeZone)
  return { start_date: shiftDate(today, -30), end_date: shiftDate(today, 1) }
}

// Kino-convert ang UTC date-only inputs sa eksaktong midnight bounds.
export function utcRefreshRange(start: string, end: string) {
  return { requested_start: start + 'T00:00:00Z', requested_end: end + 'T00:00:00Z' }
}

