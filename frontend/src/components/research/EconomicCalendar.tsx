import { useEconomicEvents } from '../../hooks/useEconomicContext'
import { EVENT_STATUSES, EVENT_TYPES } from '../../types/economicContext'
import type { EconomicSource, EventsQuery, EventStatus, EventType, EventVersion } from '../../types/economicContext'
import { formatEconomicTimestamp, formatUtc, label, MISSING } from '../../utils/economicContextFormatting'
import { DateFields, Pagination, ProviderFilter, RequestContent, ResearchPanel } from './ResearchFields'

// Ipinapakita ang filterable at paginated economic calendar.
export function EconomicCalendar({ sources, selected, onSelect, revision }: {
  sources: EconomicSource[]; selected: EventVersion | null; onSelect: (event: EventVersion | null) => void; revision: number
}) {
  const { state, query, filter, paginate, retry, validRange } = useEconomicEvents(revision)

  // Nililinis ang selection kapag nagbago ang calendar query.
  function changeFilter(values: Partial<EventsQuery>) {
    onSelect(null)
    filter(values)
  }

  return <ResearchPanel title="Economic calendar">
    <p className="economic-muted">US Eastern calendar dates · Start inclusive, end exclusive · Up to 366 days. Released events with unknown schedule and release dates use their published date.</p>
    <div className="economic-filters">
      <DateFields prefix="Calendar" zone="ET" start={query.start_date} end={query.end_date} onChange={changeFilter} />
      <label>Event type<select value={query.event_type ?? ''} onChange={e => changeFilter({ event_type: (e.target.value || undefined) as EventType | undefined })}>
        <option value="">All event types</option>{EVENT_TYPES.map(type => <option key={type} value={type}>{label(type)}</option>)}
      </select></label>
      <label>Event status<select value={query.status ?? ''} onChange={e => changeFilter({ status: (e.target.value || undefined) as EventStatus | undefined })}>
        <option value="">All statuses</option>{EVENT_STATUSES.map(status => <option key={status} value={status}>{label(status)}</option>)}
      </select></label>
      <ProviderFilter name="Calendar" sources={sources} value={query.provider_code} onChange={provider_code => changeFilter({ provider_code })} />
    </div>
    {!validRange ? <p role="alert">Choose an end date after the start date, within 366 days.</p> :
      <RequestContent state={state} retry={retry}>{page => <>
        <p className="economic-muted">Stored snapshot {formatUtc(page.snapshot_at)}</p>
        {page.items.length === 0 ? <p className="economic-message">No stored events match these filters.</p> :
          <div className="economic-table-scroll"><table className="economic-table">
            <thead><tr><th>Event</th><th>Scheduled</th><th>Released</th><th>Status</th><th>Provider</th></tr></thead>
            <tbody>{page.items.map(event => <tr key={event.version_id} data-selected={selected?.event_id === event.event_id && selected.provenance.provider_code === event.provenance.provider_code}>
              <td><button className="economic-link-button" aria-pressed={selected?.event_id === event.event_id && selected.provenance.provider_code === event.provenance.provider_code} onClick={() => onSelect(event)}>{event.title}</button>
                <small>{label(event.event_type)} · {event.reference_period ?? MISSING}</small>
                {event.status === 'released' && event.scheduled.precision === 'unknown' &&
                  event.released.precision === 'unknown' && event.provenance.published.precision !== 'unknown' &&
                  <small>Published {formatEconomicTimestamp(event.provenance.published)}</small>}
              </td>
              <td>{formatEconomicTimestamp(event.scheduled)}</td><td>{formatEconomicTimestamp(event.released)}</td>
              <td><span className="economic-badge" data-status={event.status}>{label(event.status)}</span></td><td>{event.provenance.provider_code}</td>
            </tr>)}</tbody>
          </table></div>}
        <Pagination page={page.pagination} onChange={offset => { onSelect(null); paginate(offset) }} />
      </>}</RequestContent>}
  </ResearchPanel>
}

