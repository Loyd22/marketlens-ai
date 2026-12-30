export const EVENT_TYPES = ['cpi_release', 'nfp_release', 'fed_rate_decision', 'fomc_statement'] as const
export const EVENT_STATUSES = ['scheduled', 'released', 'postponed', 'cancelled'] as const
export const INDICATORS = ['cpi_mom', 'cpi_yoy', 'core_cpi_mom', 'core_cpi_yoy', 'nfp_change', 'fed_rate_lower', 'fed_rate_upper'] as const
export const NEWS_CATEGORIES = ['inflation', 'employment', 'monetary_policy', 'gold', 'other'] as const
export const CAPABILITIES = ['calendar', 'observations', 'news'] as const
export const VALUE_TYPES = ['actual', 'forecast', 'previous'] as const
export const ATTEMPT_STATUSES = ['running', 'completed', 'partial', 'failed'] as const
export const REFRESH_STATUSES = ['pending', 'running', 'retry_wait', 'completed', 'partial', 'failed'] as const
export const PRECISIONS = ['second', 'minute', 'date_only', 'unknown'] as const
export const UNITS = ['percent', 'jobs'] as const

export type EventType = typeof EVENT_TYPES[number]
export type EventStatus = typeof EVENT_STATUSES[number]
export type Indicator = typeof INDICATORS[number]
export type NewsCategory = typeof NEWS_CATEGORIES[number]
export type Capability = typeof CAPABILITIES[number]
export type ValueType = typeof VALUE_TYPES[number]
export type AttemptStatus = typeof ATTEMPT_STATUSES[number]
export type RefreshStatus = typeof REFRESH_STATUSES[number]
export type Precision = typeof PRECISIONS[number]
export type EconomicUnit = typeof UNITS[number]

export interface PaginationQuery {
  limit: number
  offset: number
}

export interface DateRangeQuery extends PaginationQuery {
  start_date: string
  end_date: string
  provider_code?: string
}

export interface EventsQuery extends DateRangeQuery {
  event_type?: EventType
  status?: EventStatus
}

export interface NewsQuery extends DateRangeQuery {
  category?: NewsCategory
}

export interface EconomicPage<T> {
  snapshot_at: string
  pagination: PaginationQuery & { has_more: boolean }
  items: T[]
}

export interface EconomicTimestamp {
  at: string | null
  date: string | null
  precision: Precision
}

export interface Provenance {
  provider_code: string
  publisher: string
  source_url: string | null
  external_id: string | null
  source_version: string | null
  published: EconomicTimestamp
  provider_seen_at: string | null
  retrieved_at: string
  import_attempt_id: number
  content_hash: string
}

export interface EventIdentity {
  event_id: number
  event_key: string
  event_type: EventType
  country: 'US'
  reference_period: string | null
}

export interface EventVersion extends EventIdentity {
  version_id: number
  version_key: string
  title: string
  status: EventStatus
  scheduled: EconomicTimestamp
  released: EconomicTimestamp
  provenance: Provenance
}

export interface ObservationVersion {
  observation_id: number
  version_id: number
  event_id: number
  version_key: string
  indicator: Indicator
  value_type: ValueType
  value: string
  unit: EconomicUnit
  reference_period: string | null
  provenance: Provenance
}

export interface ObservationGroup {
  event_id: number
  provider_code: string
  indicator: Indicator
  unit: EconomicUnit
  reference_period: string | null
  actual: ObservationVersion | null
  forecast: ObservationVersion | null
  previous: ObservationVersion | null
}

export interface EventDetail extends EventIdentity {
  snapshot_at: string
  versions: EventVersion[]
  observations: ObservationGroup[]
}

export interface NewsArticle {
  article_id: number
  article_key: string
  headline: string
  description: string | null
  category: NewsCategory
  provenance: Provenance
}

export interface SourceFreshness {
  capability: Capability
  last_attempt_at: string | null
  last_attempt_status: AttemptStatus | null
  last_attempt_failure_code: string | null
  last_result_at: string | null
  last_result_status: 'completed' | 'partial' | null
}

export interface EconomicSource {
  provider_code: string
  name: string
  website_url: string | null
  configured: boolean
  registered: boolean
  database_active: boolean | null
  available: boolean
  capabilities: Capability[]
  freshness: SourceFreshness[]
}

export interface SourcesResponse {
  snapshot_at: string
  sources: EconomicSource[]
}

export interface RefreshRequest {
  requested_start: string
  requested_end: string
}

export interface RegisteredRefresh {
  operation_id: number
  created: boolean
  status: RefreshStatus
  unit_ids: number[]
}

export interface ImportCounts {
  received_count: number
  inserted_count: number
  duplicate_count: number
  revision_count: number
  rejected_count: number
  conflict_count: number
  persisted_count: number
}

export interface ImportAttempt {
  attempt_id: number
  attempt_number: number
  status: AttemptStatus
  started_at: string
  completed_at: string | null
  counts: ImportCounts
  failure_code: string | null
  message: string | null
  has_diagnostic: boolean
}

export interface RefreshUnit extends RefreshRequest {
  unit_id: number
  provider_code: string
  capability: Capability
  status: RefreshStatus
  max_attempts: number
  next_retry_at: string | null
  attempts: ImportAttempt[]
}

export type RefreshProgress = Record<RefreshStatus, number> & {
  total: number
  finished: number
  remaining: number
  progress_percentage: number
}

export interface RefreshSnapshot extends RefreshRequest {
  operation_id: number
  snapshot_at: string
  status: RefreshStatus
  created_at: string
  started_at: string | null
  completed_at: string | null
  progress: RefreshProgress
  counts: ImportCounts
  units: RefreshUnit[]
}

