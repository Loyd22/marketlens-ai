import { useCallback, useState } from 'react'
import { useEconomicSources } from '../../hooks/useEconomicContext'
import type { EventVersion } from '../../types/economicContext'
import { EconomicCalendar } from './EconomicCalendar'
import { EconomicEventDetail } from './EconomicEventDetail'
import { EconomicNews } from './EconomicNews'
import { EconomicRefreshPanel } from './EconomicRefreshPanel'
import { EconomicSourceStatus } from './EconomicSourceStatus'
import { ResearchPanel } from './ResearchFields'
import './ResearchCenter.css'

// Pinagsasama ang refresh, stored economic data, at research filters.
export function ResearchCenter() {
  const [revision, setRevision] = useState(0)
  const [selected, setSelected] = useState<EventVersion | null>(null)
  const sources = useEconomicSources(revision)
  const providers = sources.state.status === 'success' ? sources.state.data.sources : []

  // Nire-reload ang lahat ng stored query pagkatapos ng terminal refresh.
  const reload = useCallback(() => setRevision(previous => previous + 1), [])

  return <div className="economic-research">
    <header className="economic-heading">
      <div><span className="eyebrow">FUNDAMENTAL RESEARCH</span><h1>Research Center</h1><p>US economic events, macroeconomic observations and official news.</p></div>
      <button onClick={reload}>Reload stored data</button>
    </header>
    <EconomicRefreshPanel onTerminal={reload} />
    <EconomicSourceStatus state={sources.state} retry={sources.retry} />
    <div className="economic-workspace">
      <EconomicCalendar sources={providers} selected={selected} onSelect={setSelected} revision={revision} />
      {selected ? <EconomicEventDetail key={`${selected.event_id}-${selected.provenance.provider_code}`} event={selected} revision={revision} /> :
        <ResearchPanel title="Event details"><p className="economic-message">Select a calendar event to view its observations and revision history.</p></ResearchPanel>}
    </div>
    <EconomicNews sources={providers} revision={revision} />
  </div>
}

