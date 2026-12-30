import type { ReactNode } from 'react'
import type { EconomicLoad } from '../../hooks/useEconomicContext'
import type { EconomicSource, PaginationQuery, Provenance } from '../../types/economicContext'
import { formatEconomicTimestamp, formatUtc, MISSING, safeExternalUrl } from '../../utils/economicContextFormatting'

// Nagbibigay ng consistent panel heading sa Research Center.
export function ResearchPanel({ title, children, className = '' }: { title: string; children: ReactNode; className?: string }) {
  return <section className={`economic-panel ${className}`} aria-label={title}>
    <h2>{title}</h2>
    <div className="economic-panel-body">{children}</div>
  </section>
}

// Ipinapakita ang independent loading, error, at success states.
export function RequestContent<T>({ state, retry, children }: {
  state: EconomicLoad<T>; retry: () => void; children: (data: T) => ReactNode
}) {
  if (state.status === 'loading') return <p role="status" className="economic-message">Loading stored data…</p>
  if (state.status === 'error') return <div className="economic-message"><p role="alert">{state.message}</p><button onClick={retry}>Retry request</button></div>
  return <>{children(state.data)}</>
}

// Nagpapakita ng exclusive date range na may timezone label.
export function DateFields({ prefix, start, end, zone, onChange, disabled = false }: {
  prefix: string; start: string; end: string; zone: string; onChange: (values: { start_date?: string; end_date?: string }) => void; disabled?: boolean
}) {
  return <>
    <label>{prefix} start ({zone})<input type="date" value={start} disabled={disabled} onChange={e => onChange({ start_date: e.target.value })} /></label>
    <label>{prefix} end, exclusive ({zone})<input type="date" value={end} disabled={disabled} onChange={e => onChange({ end_date: e.target.value })} /></label>
  </>
}

// Pinapanatiling selectable ang inactive providers para sa historical data.
export function ProviderFilter({ value, sources, onChange, name }: {
  value?: string; sources: EconomicSource[]; onChange: (value?: string) => void; name: string
}) {
  return <label>{name} provider<select value={value ?? ''} onChange={e => onChange(e.target.value || undefined)}>
    <option value="">All providers</option>
    {value && !sources.some(source => source.provider_code === value) && <option value={value}>{value}</option>}
    {sources.map(source => <option key={source.provider_code} value={source.provider_code}>{source.name}{source.available ? '' : ' (unavailable)'}</option>)}
  </select></label>
}

// Gumagamit ng backend pagination at maximum offset.
export function Pagination({ page, onChange }: { page: PaginationQuery & { has_more: boolean }; onChange: (offset: number) => void }) {
  const atLimit = page.offset + page.limit > 10000
  return <div className="economic-pagination">
    <button disabled={page.offset === 0} onClick={() => onChange(Math.max(0, page.offset - page.limit))}>Previous</button>
    <span>Page {Math.floor(page.offset / page.limit) + 1}{page.has_more && atLimit ? ' · Narrow filters for more results' : ''}</span>
    <button disabled={!page.has_more || atLimit} onClick={() => onChange(page.offset + page.limit)}>Next</button>
  </div>
}

// Nagbubukas lamang ng validated external URL.
export function ExternalSource({ url, children }: { url: string | null; children: ReactNode }) {
  const safe = safeExternalUrl(url)
  return safe ? <a href={safe} target="_blank" rel="noopener noreferrer">{children} ↗</a> : <span>{children}</span>
}

// Ipinapakita ang publisher at magkakahiwalay na evidence timestamps.
export function Evidence({ provenance }: { provenance: Provenance }) {
  return <details className="economic-evidence">
    <summary>{provenance.publisher} · {provenance.provider_code} · Provenance</summary>
    <dl className="economic-facts">
      <dt>Published</dt><dd>{formatEconomicTimestamp(provenance.published)}</dd>
      <dt>Provider seen</dt><dd>{formatUtc(provenance.provider_seen_at)}</dd>
      <dt>Retrieved</dt><dd>{formatUtc(provenance.retrieved_at)}</dd>
      <dt>External ID</dt><dd>{provenance.external_id ?? MISSING}</dd>
      <dt>Source version</dt><dd>{provenance.source_version ?? MISSING}</dd>
      <dt>Import attempt</dt><dd>#{provenance.import_attempt_id}</dd>
      <dt>Content hash</dt><dd className="economic-hash">{provenance.content_hash}</dd>
      <dt>Source</dt><dd><ExternalSource url={provenance.source_url}>{safeExternalUrl(provenance.source_url) ? 'Original source' : MISSING}</ExternalSource></dd>
    </dl>
  </details>
}

