import type { EconomicLoad } from '../../hooks/useEconomicContext'
import type { SourcesResponse } from '../../types/economicContext'
import { formatUtc, label, MISSING } from '../../utils/economicContextFormatting'
import { ExternalSource, RequestContent, ResearchPanel } from './ResearchFields'

// Ipinapakita ang provider configuration at retrieval evidence kada capability.
export function EconomicSourceStatus({ state, retry }: { state: EconomicLoad<SourcesResponse>; retry: () => void }) {
  return <ResearchPanel title="Economic providers">
    <p className="economic-muted">Retrieval results describe import attempts. Economic coverage and freshness are unverified.</p>
    <RequestContent state={state} retry={retry}>{data => <>
      <p className="economic-muted">Status snapshot {formatUtc(data.snapshot_at)}</p>
      {data.sources.length === 0 && <p className="economic-message">No economic providers found.</p>}
      <div className="economic-provider-grid">{data.sources.map(source => <article className="economic-item" key={source.provider_code}>
        <div className="economic-item-heading"><h3><ExternalSource url={source.website_url}>{source.name}</ExternalSource></h3>
          <span className="economic-badge" data-status={source.available ? 'completed' : 'failed'}>{source.available ? 'Available' : 'Unavailable'}</span></div>
        <p className="economic-muted">{source.provider_code}</p>
        <dl className="economic-facts">
          <dt>Configured</dt><dd>{source.configured ? 'Yes' : 'No'}</dd>
          <dt>Registered in database</dt><dd>{source.registered ? 'Yes' : 'No'}</dd>
          <dt>Database active</dt><dd>{source.database_active === null ? MISSING : source.database_active ? 'Yes' : 'No'}</dd>
          <dt>Capabilities</dt><dd>{source.capabilities.map(label).join(', ') || MISSING}</dd>
        </dl>
        {!source.available && <p className="economic-muted">Stored historical records remain accessible.</p>}
        {source.freshness.length === 0 && <p>No retrieval history available.</p>}
        {source.freshness.map(entry => <div className="economic-subsection" key={entry.capability}>
          <strong>{label(entry.capability)}</strong>
          <dl className="economic-facts">
            <dt>Last attempt</dt><dd>{formatUtc(entry.last_attempt_at)} · {entry.last_attempt_status ? label(entry.last_attempt_status) : MISSING}</dd>
            <dt>Last result</dt><dd>{formatUtc(entry.last_result_at)} · {entry.last_result_status ? label(entry.last_result_status) : MISSING}</dd>
            <dt>Failure code</dt><dd>{entry.last_attempt_failure_code ?? MISSING}</dd>
          </dl>
        </div>)}
      </article>)}</div>
    </>}</RequestContent>
  </ResearchPanel>
}

