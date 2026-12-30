import {
  ATTEMPT_STATUSES, CAPABILITIES, EVENT_STATUSES, EVENT_TYPES, INDICATORS,
  NEWS_CATEGORIES, PRECISIONS, REFRESH_STATUSES, UNITS, VALUE_TYPES,
} from '../types/economicContext'
import type {
  EconomicPage, EconomicSource, EconomicTimestamp, EventDetail, EventIdentity,
  EventsQuery, EventVersion, ImportAttempt, ImportCounts, NewsArticle, NewsQuery,
  ObservationGroup, ObservationVersion, PaginationQuery, Provenance, RefreshProgress,
  RefreshRequest, RefreshSnapshot, RefreshUnit, RegisteredRefresh, SourceFreshness,
  SourcesResponse,
} from '../types/economicContext'

const BASE = (import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000').replace(/\/+$/, '') + '/api/v1/economic-context'

// Nagbibigay ng ligtas na mensahe at HTTP status sa UI.
export class EconomicApiError extends Error {
  readonly status?: number

  // Itinatago ang status para sa tamang recovery action.
  constructor(message: string, status?: number) {
    super(message)
    this.status = status
  }
}

type Validator<T> = (value: unknown) => value is T
type Shape<T> = { [K in keyof T]-?: Validator<T[K]> }

// Tinitiyak na bawat required field ay may tamang uri.
function shape<T>(fields: Shape<T>): Validator<T> {
  return (value): value is T => {
    if (typeof value !== 'object' || value === null || Array.isArray(value)) return false
    const record = value as Record<string, unknown>
    return Object.entries<Validator<unknown>>(fields).every(([key, check]) => check(record[key]))
  }
}

// Pinapayagan ang tahasang null ayon sa API contract.
function nullable<T>(check: Validator<T>): Validator<T | null> {
  return (value): value is T | null => value === null || check(value)
}

// Sinusuri ang bawat item ng JSON array.
function array<T>(check: Validator<T>): Validator<T[]> {
  return (value): value is T[] => Array.isArray(value) && value.every(check)
}

// Tinatanggap lamang ang mga kilalang enum value.
function oneOf<T extends string>(values: readonly T[]): Validator<T> {
  return (value): value is T => typeof value === 'string' && values.some(item => item === value)
}

// Mga pangunahing validator na hindi nagko-convert ng numerical values.
const str: Validator<string> = (value): value is string => typeof value === 'string'
const nonempty: Validator<string> = (value): value is string => str(value) && value.trim().length > 0
const bool: Validator<boolean> = (value): value is boolean => typeof value === 'boolean'
const count: Validator<number> = (value): value is number =>
  typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
const id: Validator<number> = (value): value is number => count(value) && value > 0
const provider: Validator<string> = (value): value is string => str(value) && /^[a-z][a-z0-9_]{0,49}$/.test(value)
const decimal: Validator<string> = (value): value is string => str(value) && /^-?\d+(?:\.\d+)?$/.test(value)
const hash: Validator<string> = (value): value is string => str(value) && /^[a-f0-9]{64}$/.test(value)
const percentage: Validator<number> = (value): value is number =>
  typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= 100

// Sinusuri ang tunay na calendar date nang walang local timezone conversion.
export function isCalendarDate(value: unknown): value is string {
  if (!str(value) || !/^\d{4}-\d{2}-\d{2}$/.test(value) || value.startsWith('0000')) return false
  const date = new Date(value + 'T00:00:00Z')
  return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value
}

// Tinatanggap ang UTC timestamp na ginagamit ng backend, kasama ang microseconds.
function utc(value: unknown): value is string {
  return str(value) && /^\d{4}-\d{2}-\d{2}T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(value)
    && isCalendarDate(value.slice(0, 10)) && Number.isFinite(Date.parse(value))
}

// Tinitiyak ang exclusive end at 366-day maximum sa parehong date selectors.
export function validDateRange(start: string, end: string): boolean {
  return isCalendarDate(start) && isCalendarDate(end) && start < end &&
    Date.parse(end) - Date.parse(start) <= 366 * 86400000
}

const timestampShape = shape<EconomicTimestamp>({
  at: nullable(utc), date: nullable(isCalendarDate), precision: oneOf(PRECISIONS),
})

// Pinapanatili ang precision nang hindi nag-iimbento ng oras.
function timestamp(value: unknown): value is EconomicTimestamp {
  if (!timestampShape(value)) return false
  if (value.precision === 'unknown') return value.at === null && value.date === null
  if (value.precision === 'date_only') return value.at === null && value.date !== null
  return value.at !== null && value.date === null &&
    !/\.\d*[1-9]/.test(value.at) &&
    (value.precision !== 'minute' || value.at.slice(17, 19) === '00')
}

const provenance = shape<Provenance>({
  provider_code: provider, publisher: nonempty, source_url: nullable(str),
  external_id: nullable(str), source_version: nullable(str), published: timestamp,
  provider_seen_at: nullable(utc), retrieved_at: utc, import_attempt_id: id, content_hash: hash,
})

const identityFields: Shape<EventIdentity> = {
  event_id: id, event_key: nonempty, event_type: oneOf(EVENT_TYPES),
  country: oneOf(['US']), reference_period: nullable(isCalendarDate),
}
const eventVersion = shape<EventVersion>({
  ...identityFields, version_id: id, version_key: nonempty, title: nonempty,
  status: oneOf(EVENT_STATUSES), scheduled: timestamp, released: timestamp, provenance,
})
const observation = shape<ObservationVersion>({
  observation_id: id, version_id: id, event_id: id, version_key: nonempty,
  indicator: oneOf(INDICATORS), value_type: oneOf(VALUE_TYPES), value: decimal,
  unit: oneOf(UNITS), reference_period: nullable(isCalendarDate), provenance,
})
const groupShape = shape<ObservationGroup>({
  event_id: id, provider_code: provider, indicator: oneOf(INDICATORS),
  unit: oneOf(UNITS), reference_period: nullable(isCalendarDate),
  actual: nullable(observation), forecast: nullable(observation), previous: nullable(observation),
})

// Sinisigurong magkakapareho ang source, unit at reference period ng grouped values.
function group(value: unknown): value is ObservationGroup {
  return groupShape(value) && VALUE_TYPES.every(type => {
    const item = value[type]
    return item === null || (
      item.event_id === value.event_id && item.indicator === value.indicator &&
      item.unit === value.unit && item.reference_period === value.reference_period &&
      item.provenance.provider_code === value.provider_code && item.value_type === type
    )
  })
}

const detail = shape<EventDetail>({
  ...identityFields, snapshot_at: utc, versions: array(eventVersion), observations: array(group),
})
const news = shape<NewsArticle>({
  article_id: id, article_key: nonempty, headline: nonempty, description: nullable(str),
  category: oneOf(NEWS_CATEGORIES), provenance,
})
const freshness = shape<SourceFreshness>({
  capability: oneOf(CAPABILITIES), last_attempt_at: nullable(utc),
  last_attempt_status: nullable(oneOf(ATTEMPT_STATUSES)), last_attempt_failure_code: nullable(str),
  last_result_at: nullable(utc), last_result_status: nullable(oneOf(['completed', 'partial'])),
})
const sourceShape = shape<EconomicSource>({
  provider_code: provider, name: nonempty, website_url: nullable(str), configured: bool,
  registered: bool, database_active: nullable(bool), available: bool,
  capabilities: array(oneOf(CAPABILITIES)), freshness: array(freshness),
})

// Sinusuri ang consistency ng provider availability.
function source(value: unknown): value is EconomicSource {
  return sourceShape(value) && value.registered === (value.database_active !== null) &&
    value.available === (value.configured && value.registered && value.database_active === true)
}
const sources = shape<SourcesResponse>({ snapshot_at: utc, sources: array(source) })

// Vine-verify ang pagination metadata at page size.
function page<T>(item: Validator<T>, query: PaginationQuery): Validator<EconomicPage<T>> {
  const check = shape<EconomicPage<T>>({
    snapshot_at: utc,
    pagination: shape<EconomicPage<T>['pagination']>({ limit: id, offset: count, has_more: bool }),
    items: array(item),
  })
  return (value): value is EconomicPage<T> => check(value) &&
    value.pagination.limit === query.limit && value.pagination.offset === query.offset &&
    value.items.length <= query.limit
}

const countsShape = shape<ImportCounts>({
  received_count: count, inserted_count: count, duplicate_count: count, revision_count: count,
  rejected_count: count, conflict_count: count, persisted_count: count,
})

// Binabantayan ang import accounting bago ipakita ang statistics.
function counts(value: unknown): value is ImportCounts {
  return countsShape(value) && value.persisted_count === value.inserted_count + value.revision_count &&
    value.received_count === value.persisted_count + value.duplicate_count + value.rejected_count + value.conflict_count
}
const attempt = shape<ImportAttempt>({
  attempt_id: id, attempt_number: id, status: oneOf(ATTEMPT_STATUSES), started_at: utc,
  completed_at: nullable(utc), counts, failure_code: nullable(str), message: nullable(str), has_diagnostic: bool,
})
const rangeFields = { requested_start: utc, requested_end: utc }
const unitShape = shape<RefreshUnit>({
  ...rangeFields, unit_id: id, provider_code: provider, capability: oneOf(CAPABILITIES),
  status: oneOf(REFRESH_STATUSES), max_attempts: id, next_retry_at: nullable(utc), attempts: array(attempt),
})

// Sinusuri ang retry budget, interval at retry schedule.
function unit(value: unknown): value is RefreshUnit {
  return unitShape(value) && value.max_attempts <= 3 && value.attempts.length <= value.max_attempts &&
    Date.parse(value.requested_start) < Date.parse(value.requested_end) &&
    (value.status === 'retry_wait') === (value.next_retry_at !== null)
}
const progress = shape<RefreshProgress>({
  total: id, pending: count, running: count, retry_wait: count, completed: count,
  partial: count, failed: count, finished: count, remaining: count, progress_percentage: percentage,
})
const snapshotShape = shape<RefreshSnapshot>({
  ...rangeFields, operation_id: id, snapshot_at: utc, status: oneOf(REFRESH_STATUSES),
  created_at: utc, started_at: nullable(utc), completed_at: nullable(utc), progress, counts, units: array(unit),
})

// Tinitiyak na tugma ang progress sa aktuwal na unit statuses.
function snapshot(value: unknown): value is RefreshSnapshot {
  if (!snapshotShape(value)) return false
  const p = value.progress
  const expectedTerminal = p.completed === p.total ? 'completed' : p.failed === p.total ? 'failed' : 'partial'
  return Date.parse(value.requested_start) < Date.parse(value.requested_end) &&
    p.total === value.units.length && REFRESH_STATUSES.every(status =>
      p[status] === value.units.filter(item => item.status === status).length) &&
    new Set(value.units.map(item => item.unit_id)).size === value.units.length &&
    p.finished === p.completed + p.partial + p.failed && p.remaining === p.total - p.finished &&
    Math.abs(p.progress_percentage - p.finished / p.total * 100) <= 0.00501 &&
    (isActive(value.status) || (p.remaining === 0 && value.status === expectedTerminal))
}

const registered = shape<RegisteredRefresh>({
  operation_id: id, created: bool, status: oneOf(REFRESH_STATUSES), unit_ids: array(id),
})

// Tinutukoy kung kailangan pang i-monitor ang operation.
export function isActive(status: RefreshSnapshot['status']): boolean {
  return status === 'pending' || status === 'running' || status === 'retry_wait'
}

// I-serialize lamang ang supplied query parameters.
function queryString(query: object): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== '') params.set(key, String(value))
  }
  return params.size ? '?' + params.toString() : ''
}

// Pinipigilan ang unsafe IDs bago gumawa ng URL.
function checkedId(value: number): number {
  if (!id(value)) throw new EconomicApiError('Invalid economic record ID.')
  return value
}

// Pinipigilan ang invalid page requests.
function checkPage(query: PaginationQuery): void {
  if (!id(query.limit) || query.limit > 100 || !count(query.offset) || query.offset > 10000) {
    throw new EconomicApiError('Invalid economic pagination.')
  }
}

// I-sanitize ang HTTP errors at i-validate ang JSON bago ibalik sa hooks.
async function request<T>(path: string, validator: Validator<T>, signal?: AbortSignal, body?: RefreshRequest): Promise<{ data: T; status: number }> {
  let response: Response
  try {
    response = await fetch(BASE + path, {
      method: body ? 'POST' : 'GET', cache: 'no-store', signal,
      headers: body ? { Accept: 'application/json', 'Content-Type': 'application/json' } : { Accept: 'application/json' },
      ...(body ? { body: JSON.stringify(body) } : {}),
    })
  } catch (error) {
    if (signal?.aborted) throw error
    throw new EconomicApiError(body
      ? 'Registration connection lost. Check existing operations before submitting again.'
      : 'Cannot connect to the economic context API.')
  }
  if (!response.ok) {
    const messages: Record<number, string> = {
      409: 'A conflicting economic refresh is already active.',
      422: 'The economic request failed validation. Check your filters or UTC range.',
      503: 'Economic context is currently unavailable. Check the backend and provider configuration.',
      404: 'The requested economic record was not found.',
    }
    throw new EconomicApiError(messages[response.status] ?? `Economic request failed (HTTP ${response.status}).`, response.status)
  }
  let data: unknown
  try {
    data = await response.json()
  } catch {
    throw new EconomicApiError('Economic API returned invalid JSON.')
  }
  if (!validator(data)) throw new EconomicApiError('Economic API returned an invalid response.')
  return { data, status: response.status }
}

// Kinukuha ang available at inactive providers.
export async function fetchEconomicSources(signal?: AbortSignal) {
  return (await request('/sources', sources, signal)).data
}

// Kinukuha ang calendar page gamit ang Eastern date filters.
export async function fetchEconomicEvents(query: EventsQuery, signal?: AbortSignal) {
  checkPage(query)
  if (!validDateRange(query.start_date, query.end_date)) throw new EconomicApiError('Choose a valid range of up to 366 days.')
  const result = (await request('/events' + queryString(query), page(eventVersion, query), signal)).data
  if (result.items.some(item =>
    (query.provider_code && item.provenance.provider_code !== query.provider_code) ||
    (query.event_type && item.event_type !== query.event_type) ||
    (query.status && item.status !== query.status)
  )) throw new EconomicApiError('Economic calendar response does not match the filters.')
  return result
}

// Kinukuha ang event at observations mula sa parehong snapshot.
export async function fetchEconomicEvent(id: number, providerCode?: string, signal?: AbortSignal) {
  const result = (await request('/events/' + checkedId(id) + queryString({ provider_code: providerCode }), detail, signal)).data
  if (result.event_id !== id || result.versions.some(v => v.event_id !== id || v.event_key !== result.event_key ||
    v.event_type !== result.event_type || v.country !== result.country || v.reference_period !== result.reference_period ||
    (providerCode && v.provenance.provider_code !== providerCode)) ||
    result.observations.some(g => g.event_id !== id || (providerCode && g.provider_code !== providerCode))) {
    throw new EconomicApiError('Economic event identity does not match the request.')
  }
  return result
}

// Kinukuha ang history ng event ayon sa napiling provider.
export async function fetchEventVersions(id: number, query: PaginationQuery & { provider_code?: string }, signal?: AbortSignal) {
  checkPage(query)
  const result = (await request('/events/' + checkedId(id) + '/versions' + queryString(query), page(eventVersion, query), signal)).data
  if (result.items.some(v => v.event_id !== id || (query.provider_code && v.provenance.provider_code !== query.provider_code))) {
    throw new EconomicApiError('Event history identity does not match the request.')
  }
  return result
}

// Kinukuha ang revisions ng isang observation identity.
export async function fetchObservationVersions(id: number, query: PaginationQuery, signal?: AbortSignal) {
  checkPage(query)
  const result = (await request('/observations/' + checkedId(id) + '/versions' + queryString(query), page(observation, query), signal)).data
  if (result.items.some(v => v.observation_id !== id)) throw new EconomicApiError('Observation history identity does not match the request.')
  return result
}

// Kinukuha ang stored news page.
export async function fetchEconomicNews(query: NewsQuery, signal?: AbortSignal) {
  checkPage(query)
  if (!validDateRange(query.start_date, query.end_date)) throw new EconomicApiError('Choose a valid range of up to 366 days.')
  const result = (await request('/news' + queryString(query), page(news, query), signal)).data
  if (result.items.some(item => (query.provider_code && item.provenance.provider_code !== query.provider_code) ||
    (query.category && item.category !== query.category))) {
    throw new EconomicApiError('Economic news response does not match the filters.')
  }
  return result
}

const operations = '/refresh-operations'

// Nagrerehistro ng operation at sinusuri ang 200/201 reuse semantics.
export async function registerEconomicRefresh(body: RefreshRequest, signal?: AbortSignal) {
  if (!utc(body.requested_start) || !utc(body.requested_end) ||
    Date.parse(body.requested_end) <= Date.parse(body.requested_start) ||
    Date.parse(body.requested_end) - Date.parse(body.requested_start) > 366 * 86400000) {
    throw new EconomicApiError('Choose a valid UTC range of up to 366 days.', 422)
  }
  const { data, status } = await request(operations, registered, signal, body)
  if (!data.unit_ids.length || new Set(data.unit_ids).size !== data.unit_ids.length ||
    (status !== 200 && status !== 201) || data.created !== (status === 201)) {
    throw new EconomicApiError('Invalid refresh registration response. Check existing operations.')
  }
  return data
}

// Hinahanap ang active operation mula sa backend.
export async function fetchActiveEconomicRefresh(signal?: AbortSignal) {
  const data = (await request(operations + '/active', nullable(snapshot), signal)).data
  if (data && !isActive(data.status)) throw new EconomicApiError('Invalid active operation status.')
  return data
}

// Kinukuha ang pinakahuling stored operation, kung mayroon.
export async function fetchLatestEconomicRefresh(signal?: AbortSignal) {
  return (await request(operations + '/latest', nullable(snapshot), signal)).data
}

// Sinusubaybayan ang isang partikular na operation.
export async function fetchEconomicRefreshStatus(id: number, signal?: AbortSignal) {
  const data = (await request(operations + '/' + checkedId(id), snapshot, signal)).data
  if (data.operation_id !== id) throw new EconomicApiError('Refresh operation identity does not match the request.')
  return data
}

