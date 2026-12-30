import { useEventVersions, useObservationVersions } from '../../hooks/useEconomicEventDetail'
import { formatEconomicTimestamp, formatObservation, formatUtc, indicatorLabel, label, MISSING } from '../../utils/economicContextFormatting'
import { Evidence, Pagination, RequestContent } from './ResearchFields'

// Ipinapakita ang historical event versions kasama ang provenance.
export function EventRevisionHistory({ eventId, providerCode, revision }: { eventId: number; providerCode: string; revision: number }) {
  const { state, retry, paginate } = useEventVersions(eventId, providerCode, revision)
  return <section className="economic-subsection" aria-label="Event revision history">
    <h3>Event revision history</h3>
    <RequestContent state={state} retry={retry}>{page => <>
      {page.items.length === 0 && <p className="economic-message">No event versions stored.</p>}
      <div className="economic-stack">{page.items.map(event => <article className="economic-item" key={event.version_id}>
        <div className="economic-item-heading"><strong>{event.title}</strong><span className="economic-badge" data-status={event.status}>{label(event.status)}</span></div>
        <p>Version #{event.version_id} · {event.version_key}</p>
        <p>Scheduled {formatEconomicTimestamp(event.scheduled)} · Released {formatEconomicTimestamp(event.released)}</p>
        <p>Reference period {event.reference_period ?? MISSING} · Retrieved {formatUtc(event.provenance.retrieved_at)}</p>
        <Evidence provenance={event.provenance} />
      </article>)}</div>
      <Pagination page={page.pagination} onChange={paginate} />
    </>}</RequestContent>
  </section>
}

// Ipinapakita ang exact numerical revisions ng isang observation.
export function ObservationRevisionHistory({ observationId, revision }: { observationId: number; revision: number }) {
  const { state, retry, paginate } = useObservationVersions(observationId, revision)
  return <section className="economic-subsection" aria-label="Observation revision history">
    <h3>Observation revision history · #{observationId}</h3>
    <RequestContent state={state} retry={retry}>{page => <>
      {page.items.length === 0 && <p className="economic-message">No observation versions stored.</p>}
      <div className="economic-stack">{page.items.map(item => <article className="economic-item" key={item.version_id}>
        <strong>{indicatorLabel(item.indicator)} · {label(item.value_type)} · {formatObservation(item)}</strong>
        <p>Version #{item.version_id} · {item.version_key}</p>
        <p>Reference period {item.reference_period ?? MISSING} · Retrieved {formatUtc(item.provenance.retrieved_at)}</p>
        <Evidence provenance={item.provenance} />
      </article>)}</div>
      <Pagination page={page.pagination} onChange={paginate} />
    </>}</RequestContent>
  </section>
}

