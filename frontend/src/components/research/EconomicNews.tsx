import { useEconomicNews } from '../../hooks/useEconomicContext'
import { NEWS_CATEGORIES } from '../../types/economicContext'
import type { EconomicSource, NewsCategory } from '../../types/economicContext'
import { formatEconomicTimestamp, formatUtc, label, MISSING } from '../../utils/economicContextFormatting'
import { DateFields, Evidence, ExternalSource, Pagination, ProviderFilter, RequestContent, ResearchPanel } from './ResearchFields'

// Ipinapakita ang stored news bilang text, kasama ang filters at pages.
export function EconomicNews({ sources, revision }: { sources: EconomicSource[]; revision: number }) {
  const { state, query, filter, paginate, retry, validRange } = useEconomicNews(revision)
  return <ResearchPanel title="Economic news">
    <p className="economic-muted">US Eastern publication dates · End exclusive · Up to 366 days</p>
    <div className="economic-filters">
      <DateFields prefix="News" zone="ET" start={query.start_date} end={query.end_date} onChange={filter} />
      <label>News category<select value={query.category ?? ''} onChange={e => filter({ category: (e.target.value || undefined) as NewsCategory | undefined })}>
        <option value="">All categories</option>{NEWS_CATEGORIES.map(category => <option key={category} value={category}>{label(category)}</option>)}
      </select></label>
      <ProviderFilter name="News" sources={sources} value={query.provider_code} onChange={provider_code => filter({ provider_code })} />
    </div>
    {!validRange ? <p role="alert">Choose an end date after the start date, within 366 days.</p> :
      <RequestContent state={state} retry={retry}>{page => <>
        <p className="economic-muted">Stored snapshot {formatUtc(page.snapshot_at)}</p>
        {page.items.length === 0 && <p className="economic-message">No stored news matches these filters.</p>}
        <div className="economic-stack">{page.items.map(article => <article className="economic-item" key={article.article_id}>
          <p className="economic-muted">{label(article.category)} · {article.provenance.publisher} · Published {formatEconomicTimestamp(article.provenance.published)}</p>
          <h3><ExternalSource url={article.provenance.source_url}>{article.headline}</ExternalSource></h3>
          <p>{article.description ?? MISSING}</p>
          <Evidence provenance={article.provenance} />
        </article>)}</div>
        <Pagination page={page.pagination} onChange={paginate} />
      </>}</RequestContent>}
  </ResearchPanel>
}

