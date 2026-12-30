import { useCallback, useState } from 'react'
import { fetchEconomicEvent, fetchEventVersions, fetchObservationVersions } from '../services/economicContextApi'
import { PAGE_SIZE, useEconomicRequest } from './useEconomicContext'

// Kinukuha ang detail ng eksaktong event at provider na pinili.
export function useEconomicEventDetail(eventId: number, providerCode: string, revision: number) {
  const load = useCallback((signal: AbortSignal) => fetchEconomicEvent(eventId, providerCode, signal), [eventId, providerCode])
  return useEconomicRequest(load, revision)
}

// Namamahala sa pag-page ng event version history.
export function useEventVersions(eventId: number, providerCode: string, revision: number) {
  const [offset, paginate] = useState(0)
  const load = useCallback((signal: AbortSignal) => fetchEventVersions(eventId, {
    provider_code: providerCode, limit: PAGE_SIZE, offset,
  }, signal), [eventId, providerCode, offset])
  return { ...useEconomicRequest(load, revision), paginate }
}

// Namamahala sa pag-page ng observation version history.
export function useObservationVersions(observationId: number, revision: number) {
  const [offset, paginate] = useState(0)
  const load = useCallback((signal: AbortSignal) => fetchObservationVersions(observationId, {
    limit: PAGE_SIZE, offset,
  }, signal), [observationId, offset])
  return { ...useEconomicRequest(load, revision), paginate }
}

