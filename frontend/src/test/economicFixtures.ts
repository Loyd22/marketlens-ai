import type { EconomicPage, EconomicSource, EventDetail, EventVersion, ImportCounts, NewsArticle, ObservationVersion, Provenance, RefreshSnapshot, RefreshStatus } from '../types/economicContext'

export const NOW = '2026-12-30T12:00:00Z'
export const RANGE = { requested_start: '2026-12-01T00:00:00Z', requested_end: '2026-12-31T00:00:00Z' }
export const PROVENANCE: Provenance = {
  provider_code: 'federal_reserve', publisher: 'Synthetic Fed', source_url: 'https://example.com/source',
  external_id: null, source_version: null, published: { at: NOW, date: null, precision: 'second' },
  provider_seen_at: null, retrieved_at: NOW, import_attempt_id: 1, content_hash: 'a'.repeat(64),
}
export const EVENT: EventVersion = {
  event_id: 1, event_key: 'synthetic-event', event_type: 'fed_rate_decision', country: 'US',
  reference_period: '2026-12-01', version_id: 2, version_key: 'version-2', title: 'Synthetic rate decision',
  status: 'released', scheduled: { at: null, date: '2026-12-15', precision: 'date_only' },
  released: { at: NOW, date: null, precision: 'minute' }, provenance: PROVENANCE,
}
export const OBSERVATION: ObservationVersion = {
  observation_id: 3, version_id: 4, event_id: 1, version_key: 'observation-4',
  indicator: 'fed_rate_lower', value_type: 'actual', value: '3.250000000000000001', unit: 'percent',
  reference_period: EVENT.reference_period, provenance: PROVENANCE,
}
export const DETAIL: EventDetail = {
  event_id: EVENT.event_id, event_key: EVENT.event_key, event_type: EVENT.event_type, country: EVENT.country,
  reference_period: EVENT.reference_period, snapshot_at: NOW, versions: [EVENT],
  observations: [{ event_id: 1, provider_code: PROVENANCE.provider_code, indicator: OBSERVATION.indicator,
    unit: OBSERVATION.unit, reference_period: OBSERVATION.reference_period, actual: OBSERVATION, forecast: null, previous: null }],
}
export const SOURCE: EconomicSource = {
  provider_code: PROVENANCE.provider_code, name: 'Synthetic Fed', website_url: null,
  configured: false, registered: true, database_active: false, available: false,
  capabilities: ['calendar', 'observations'], freshness: [{
    capability: 'calendar', last_attempt_at: NOW, last_attempt_status: 'failed',
    last_attempt_failure_code: 'provider_access_denied', last_result_at: NOW, last_result_status: 'partial',
  }],
}
export const NEWS: NewsArticle = {
  article_id: 5, article_key: 'news-5', headline: 'Synthetic headline', description: '<img src=x onerror=alert(1)>',
  category: 'monetary_policy', provenance: { ...PROVENANCE, source_url: 'javascript:alert(1)' },
}
const COUNTS: ImportCounts = {
  received_count: 0, inserted_count: 0, duplicate_count: 0, revision_count: 0, rejected_count: 0, conflict_count: 0, persisted_count: 0,
}

// Gumagawa ng synthetic paginated response.
export function page<T>(items: T[], limit = 20, offset = 0, has_more = false): EconomicPage<T> {
  return { snapshot_at: NOW, pagination: { limit, offset, has_more }, items }
}

// Gumagawa ng isang consistent synthetic operation snapshot.
export function operation(status: RefreshStatus): RefreshSnapshot {
  const terminal = ['completed', 'partial', 'failed'].includes(status)
  return {
    ...RANGE, operation_id: 7, snapshot_at: NOW, created_at: NOW, started_at: status === 'pending' ? null : NOW,
    completed_at: terminal ? NOW : null, status, counts: COUNTS,
    progress: {
      total: 1, pending: 0, running: 0, retry_wait: 0, completed: 0, partial: 0, failed: 0,
      [status]: 1, finished: terminal ? 1 : 0, remaining: terminal ? 0 : 1, progress_percentage: terminal ? 100 : 0,
    },
    units: [{ ...RANGE, unit_id: 8, provider_code: PROVENANCE.provider_code, capability: 'calendar',
      status, max_attempts: 3, next_retry_at: status === 'retry_wait' ? NOW : null, attempts: [] }],
  }
}

// Gumagawa ng Fetch response nang walang provider calls.
export function json(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
}

