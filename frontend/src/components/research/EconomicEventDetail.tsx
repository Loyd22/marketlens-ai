import { useState } from 'react'
import { useEconomicEventDetail } from '../../hooks/useEconomicEventDetail'
import { VALUE_TYPES } from '../../types/economicContext'
import type { EventVersion, ObservationVersion } from '../../types/economicContext'
import { formatEconomicTimestamp, formatObservation, indicatorLabel, label, MISSING } from '../../utils/economicContextFormatting'
import { EventRevisionHistory, ObservationRevisionHistory } from './EconomicRevisionHistory'
import { Evidence, RequestContent, ResearchPanel } from './ResearchFields'

// Ipinapakita ang current event at magkakahiwalay na observation groups.
export function EconomicEventDetail({ event, revision }: { event: EventVersion; revision: number }) {
  const provider = event.provenance.provider_code
  const { state, retry } = useEconomicEventDetail(event.event_id, provider, revision)
  const [observation, setObservation] = useState<ObservationVersion | null>(null)

  return <ResearchPanel title="Event details">
    <RequestContent state={state} retry={retry}>{data => <>
      <p className="economic-muted">{label(data.event_type)} · {data.country} · Reference period {data.reference_period ?? MISSING}</p>
      {data.versions.length === 0 && <p className="economic-message">No current version available for this provider.</p>}
      {data.versions.map(version => <article className="economic-item" key={version.version_id}>
        <div className="economic-item-heading"><h3>{version.title}</h3><span className="economic-badge" data-status={version.status}>{label(version.status)}</span></div>
        <dl className="economic-facts"><dt>Scheduled</dt><dd>{formatEconomicTimestamp(version.scheduled)}</dd><dt>Released</dt><dd>{formatEconomicTimestamp(version.released)}</dd></dl>
        <Evidence provenance={version.provenance} />
      </article>)}
      <div className="economic-subsection">
        <h3>Macroeconomic observations</h3>
        {data.observations.length === 0 && <p className="economic-message">No numerical observations stored for this event and provider.</p>}
        <div className="economic-stack">{data.observations.map(group => <article className="economic-item" key={`${group.provider_code}-${group.indicator}-${group.unit}-${group.reference_period}`}>
          <h4>{indicatorLabel(group.indicator)}</h4>
          <p>{group.provider_code} · {label(group.unit)} · Reference period {group.reference_period ?? MISSING}</p>
          <div className="economic-values">{VALUE_TYPES.map(type => {
            const item = group[type]
            return <div key={type}><span>{label(type)}</span><strong>{formatObservation(item)}</strong>
              {item && <><button aria-pressed={observation?.observation_id === item.observation_id} onClick={() => setObservation(item)}>Revisions</button><Evidence provenance={item.provenance} /></>}
            </div>
          })}</div>
        </article>)}</div>
      </div>
      {observation && data.observations.some(group => VALUE_TYPES.some(type => group[type]?.observation_id === observation.observation_id)) &&
        <ObservationRevisionHistory key={observation.observation_id} observationId={observation.observation_id} revision={revision} />}
      <EventRevisionHistory eventId={event.event_id} providerCode={provider} revision={revision} />
    </>}</RequestContent>
  </ResearchPanel>
}

