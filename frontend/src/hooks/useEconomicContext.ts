import { useCallback, useEffect, useState } from 'react'
import { fetchEconomicEvents, fetchEconomicNews, fetchEconomicSources, validDateRange } from '../services/economicContextApi'
import type { EventsQuery, NewsQuery } from '../types/economicContext'
import { defaultDateRange } from '../utils/economicContextFormatting'

export type EconomicLoad<T> =
  | { status: 'loading' }
  | { status: 'error'; message: string }
  | { status: 'success'; data: T }

export const PAGE_SIZE = 20

// Gumagamit ng request identity at cancellation para hindi maipakita ang stale results.
export function useEconomicRequest<T>(load: (signal: AbortSignal) => Promise<T>, revision: number) {
  const [attempt, setAttempt] = useState(0)
  const [settled, setSettled] = useState<{
    load: typeof load; revision: number; attempt: number; state: EconomicLoad<T>
  } | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    // Iniimbak lamang ang resulta ng kasalukuyang request.
    async function run() {
      try {
        const data = await load(controller.signal)
        if (!controller.signal.aborted) setSettled({ load, revision, attempt, state: { status: 'success', data } })
      } catch (error) {
        if (!controller.signal.aborted) setSettled({
          load, revision, attempt,
          state: { status: 'error', message: error instanceof Error ? error.message : 'Economic request failed.' },
        })
      }
    }
    void run()
    return () => controller.abort()
  }, [load, revision, attempt])

  const state: EconomicLoad<T> = settled?.load === load && settled.revision === revision && settled.attempt === attempt
    ? settled.state : { status: 'loading' }

  // Inuulit ang GET request kapag pinili ng user.
  function retry() { setAttempt(previous => previous + 1) }

  return { state, retry }
}

// Namamahala sa calendar filters at server-side pages.
export function useEconomicEvents(revision: number) {
  const [query, setQuery] = useState<EventsQuery>(() => ({
    ...defaultDateRange('America/New_York'), limit: PAGE_SIZE, offset: 0,
  }))
  const load = useCallback((signal: AbortSignal) => fetchEconomicEvents(query, signal), [query])
  const result = useEconomicRequest(load, revision)
  // Nire-reset ang page kapag nagbago ang filter.
  function filter(values: Partial<EventsQuery>) { setQuery(previous => ({ ...previous, ...values, offset: 0 })) }
  // Lumilipat sa bounded server-side offset.
  function paginate(offset: number) { setQuery(previous => ({ ...previous, offset })) }
  return { ...result, query, filter, paginate, validRange: validDateRange(query.start_date, query.end_date) }
}

// Namamahala sa independent news filters at pagination.
export function useEconomicNews(revision: number) {
  const [query, setQuery] = useState<NewsQuery>(() => ({
    ...defaultDateRange('America/New_York'), limit: PAGE_SIZE, offset: 0,
  }))
  const load = useCallback((signal: AbortSignal) => fetchEconomicNews(query, signal), [query])
  const result = useEconomicRequest(load, revision)
  // Nire-reset ang news page kapag nagbago ang filter.
  function filter(values: Partial<NewsQuery>) { setQuery(previous => ({ ...previous, ...values, offset: 0 })) }
  // Lumilipat sa napiling news page.
  function paginate(offset: number) { setQuery(previous => ({ ...previous, offset })) }
  return { ...result, query, filter, paginate, validRange: validDateRange(query.start_date, query.end_date) }
}

// Kinukuha nang hiwalay ang source status para hindi ma-block ang historical browsing.
export function useEconomicSources(revision: number) {
  return useEconomicRequest(fetchEconomicSources, revision)
}

