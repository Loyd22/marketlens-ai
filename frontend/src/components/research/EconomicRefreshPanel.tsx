import { useState } from 'react'
import { useEconomicRefresh } from '../../hooks/useEconomicRefresh'
import { isActive, validDateRange } from '../../services/economicContextApi'
import type { ImportCounts } from '../../types/economicContext'
import { defaultDateRange, formatUtc, label, MISSING, utcRefreshRange } from '../../utils/economicContextFormatting'
import { DateFields, ResearchPanel } from './ResearchFields'

// Ipinapakita ang lahat ng classified import counts.
function ImportStatistics({ counts }: { counts: ImportCounts }) {
  return <div className="economic-statistics">
    {Object.entries(counts).map(([key, value]) => <div key={key}><span>{label(key.replace('_count', ''))}</span><strong>{value}</strong></div>)}
  </div>
}

// Nagrerehistro at nagmo-monitor ng stored economic refresh operations.
export function EconomicRefreshPanel({ onTerminal }: { onTerminal: () => void }) {
  const [range, setRange] = useState(() => defaultDateRange('UTC'))
  const refresh = useEconomicRefresh(onTerminal)
  const { snapshot } = refresh
  const validRange = validDateRange(range.start_date, range.end_date)

  return <ResearchPanel title="Economic refresh">
    <p className="economic-muted">Register a retrieval job for the separate local worker. UTC midnight bounds · Up to 366 days · End exclusive.</p>
    <form className="economic-filters" onSubmit={event => {
      event.preventDefault()
      if (validRange) void refresh.submit(utcRefreshRange(range.start_date, range.end_date))
    }}>
      <DateFields prefix="Refresh" zone="UTC" start={range.start_date} end={range.end_date} disabled={!refresh.canSubmit}
        onChange={values => setRange(previous => ({ ...previous, ...values }))} />
      <button className="economic-primary" type="submit" disabled={!validRange || !refresh.canSubmit}>{refresh.submitting ? 'Registering…' : 'Register refresh'}</button>
    </form>
    {!validRange && <p role="alert">Choose an end date after the start date, within 366 days.</p>}
    {refresh.notice && <p role="status" className="economic-message">{refresh.notice}</p>}
    {refresh.checking && <p role="status" className="economic-message">Checking stored refresh operations…</p>}
    {refresh.error && <div className="economic-message"><p role="alert">{refresh.error}</p><button onClick={refresh.retry}>Retry operation check</button></div>}
    {!refresh.checking && !refresh.error && !snapshot && <p className="economic-message">No economic refresh operations registered.</p>}
    {snapshot && <div className="economic-operation">
      <div className="economic-item-heading">
        <h3>Operation #{snapshot.operation_id}</h3>
        <span role="status" className="economic-badge" data-status={snapshot.status}>{label(snapshot.status)}</span>
      </div>
      <p>{formatUtc(snapshot.requested_start)} → {formatUtc(snapshot.requested_end)} (exclusive)</p>
      <p className="economic-muted">Created {formatUtc(snapshot.created_at)} · Started {formatUtc(snapshot.started_at)} · Completed {formatUtc(snapshot.completed_at)}</p>
      <div className="economic-progress">
        <progress aria-label="Refresh unit completion" max={snapshot.progress.total} value={snapshot.progress.finished} />
        <span>{snapshot.progress.finished} / {snapshot.progress.total} units finished · {snapshot.progress.progress_percentage}%</span>
      </div>
      <p className="economic-muted">{snapshot.progress.pending} pending · {snapshot.progress.running} running · {snapshot.progress.retry_wait} waiting to retry · {snapshot.progress.completed} completed · {snapshot.progress.partial} partial · {snapshot.progress.failed} failed</p>
      <p className="economic-muted">{isActive(snapshot.status) ? 'Checking progress every 3 seconds while active.' : 'Terminal result stored. Economic data has been requested again.'} Snapshot {formatUtc(snapshot.snapshot_at)}</p>
      <ImportStatistics counts={snapshot.counts} />
      <div className="economic-stack">{snapshot.units.map(unit => <details className="economic-item" key={unit.unit_id}>
        <summary><strong>#{unit.unit_id} · {unit.provider_code} · {label(unit.capability)}</strong> <span className="economic-badge" data-status={unit.status}>{label(unit.status)}</span></summary>
        <p>{formatUtc(unit.requested_start)} → {formatUtc(unit.requested_end)}</p>
        <p>{unit.attempts.length} / {unit.max_attempts} attempts · Next retry {formatUtc(unit.next_retry_at)}</p>
        {unit.attempts.length === 0 && <p>No attempts recorded.</p>}
        {unit.attempts.map(attempt => <div className="economic-subsection" key={attempt.attempt_id}>
          <div className="economic-item-heading"><strong>Attempt {attempt.attempt_number} · #{attempt.attempt_id}</strong><span className="economic-badge" data-status={attempt.status}>{label(attempt.status)}</span></div>
          <p>Started {formatUtc(attempt.started_at)} · Completed {formatUtc(attempt.completed_at)}</p>
          <p>Failure code {attempt.failure_code ?? MISSING}{attempt.message && ` · ${attempt.message}`}</p>
          {attempt.has_diagnostic && <p>Additional diagnostic recorded by the worker.</p>}
          <ImportStatistics counts={attempt.counts} />
        </div>)}
      </details>)}</div>
    </div>}
  </ResearchPanel>
}

