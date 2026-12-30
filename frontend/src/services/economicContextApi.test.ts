import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  fetchActiveEconomicRefresh, fetchEconomicEvent, fetchEconomicEvents, fetchEconomicNews,
  fetchEconomicSources, fetchEventVersions, fetchObservationVersions, registerEconomicRefresh,
  validDateRange,
} from './economicContextApi'
import { DETAIL, EVENT, json, NEWS, NOW, OBSERVATION, operation, page, RANGE, SOURCE } from '../test/economicFixtures'
import { defaultDateRange, formatEconomicTimestamp, formatObservation, safeExternalUrl, utcRefreshRange } from '../utils/economicContextFormatting'

const query = { start_date: '2026-03-07', end_date: '2026-03-10', limit: 20, offset: 0 }
afterEach(() => vi.unstubAllGlobals())

describe('economic API', () => {
  it('serializes Eastern dates, filters, offset and AbortSignal exactly', async () => {
    const fetch = vi.fn().mockResolvedValue(json(page([EVENT], 20, 20)))
    vi.stubGlobal('fetch', fetch)
    const signal = new AbortController().signal
    await fetchEconomicEvents({ ...query, offset: 20, provider_code: 'federal_reserve', event_type: 'fed_rate_decision', status: 'released' }, signal)
    const url = new URL(fetch.mock.calls[0][0])
    expect(url.pathname).toBe('/api/v1/economic-context/events')
    expect(Object.fromEntries(url.searchParams)).toEqual({
      start_date: query.start_date, end_date: query.end_date, limit: '20', offset: '20',
      provider_code: 'federal_reserve', event_type: 'fed_rate_decision', status: 'released',
    })
    expect(fetch.mock.calls[0][1].signal).toBe(signal)
  })

  it('keeps exact decimals and nullable observations', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json(DETAIL)))
    const result = await fetchEconomicEvent(1, 'federal_reserve')
    expect(result.observations[0].actual?.value).toBe('3.250000000000000001')
    expect(result.observations[0].forecast).toBeNull()
    expect(formatObservation(result.observations[0].previous)).toBe('Not available')
  })

  it.each([
    { ...OBSERVATION, value: 3.25 },
    { ...OBSERVATION, observation_id: Number.MAX_SAFE_INTEGER + 1 },
    { ...OBSERVATION, reference_period: '2026-11-01' },
    { ...OBSERVATION, provenance: { ...OBSERVATION.provenance, provider_code: 'bls' } },
  ])('rejects invalid observation or mixed group %#', async actual => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json({ ...DETAIL, observations: [{ ...DETAIL.observations[0], actual }] })))
    await expect(fetchEconomicEvent(1)).rejects.toThrow('invalid response')
  })

  it('rejects unsafe request identifiers before Fetch', async () => {
    const fetch = vi.fn()
    vi.stubGlobal('fetch', fetch)
    await expect(fetchEventVersions(Number.MAX_SAFE_INTEGER + 1, query)).rejects.toThrow('Invalid economic record ID')
    expect(fetch).not.toHaveBeenCalled()
  })

  it('rejects incorrect history identity and malformed pagination', async () => {
    const fetch = vi.fn().mockResolvedValueOnce(json(page([OBSERVATION]))).mockResolvedValueOnce(json(page([EVENT], 100)))
    vi.stubGlobal('fetch', fetch)
    await expect(fetchObservationVersions(9, query)).rejects.toThrow('identity')
    await expect(fetchEconomicEvents(query)).rejects.toThrow('invalid response')
  })

  it('rejects inconsistent source availability and accepts inactive history', async () => {
    const fetch = vi.fn().mockResolvedValueOnce(json({ snapshot_at: NOW, sources: [SOURCE] }))
      .mockResolvedValueOnce(json({ snapshot_at: NOW, sources: [{ ...SOURCE, available: true }] }))
    vi.stubGlobal('fetch', fetch)
    expect((await fetchEconomicSources()).sources[0].available).toBe(false)
    await expect(fetchEconomicSources()).rejects.toThrow('invalid response')
  })

  it('validates news metadata and sends category filters', async () => {
    const fetch = vi.fn().mockResolvedValue(json(page([NEWS])))
    vi.stubGlobal('fetch', fetch)
    expect((await fetchEconomicNews({ ...query, category: 'monetary_policy' })).items[0].description).toBe(NEWS.description)
    expect(new URL(fetch.mock.calls[0][0]).searchParams.get('category')).toBe('monetary_policy')
  })

  it.each([201, 200])('distinguishes registration HTTP %i and preserves UTC bounds', async status => {
    const fetch = vi.fn().mockResolvedValue(json({ operation_id: 7, created: status === 201, status: 'pending', unit_ids: [8] }, status))
    vi.stubGlobal('fetch', fetch)
    expect((await registerEconomicRefresh(RANGE)).created).toBe(status === 201)
    expect(fetch.mock.calls[0][1]).toMatchObject({ method: 'POST', body: JSON.stringify(RANGE) })
  })

  it.each([409, 422, 503])('surfaces HTTP %i without retrying a POST', async status => {
    const fetch = vi.fn().mockResolvedValue(json({}, status))
    vi.stubGlobal('fetch', fetch)
    await expect(registerEconomicRefresh(RANGE)).rejects.toMatchObject({ status })
    expect(fetch).toHaveBeenCalledTimes(1)
  })

  it('rejects inconsistent operation progress', async () => {
    const snapshot = operation('running')
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json({ ...snapshot, progress: { ...snapshot.progress, finished: 1 } })))
    await expect(fetchActiveEconomicRefresh()).rejects.toThrow('invalid response')
  })

  it('rejects fabricated seconds on minute precision', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json(page([{ ...EVENT, released: { at: '2026-12-30T12:00:01Z', date: null, precision: 'minute' } }]))))
    await expect(fetchEconomicEvents(query)).rejects.toThrow('invalid response')
  })
})

describe('economic formatting and boundaries', () => {
  it('respects DST, date-only input, and the 366-day exclusive maximum', () => {
    expect(defaultDateRange('America/New_York', new Date('2026-03-08T03:00:00Z')).end_date).toBe('2026-03-08')
    expect(defaultDateRange('UTC', new Date('2026-03-08T03:00:00Z')).end_date).toBe('2026-03-09')
    expect(validDateRange('2024-01-01', '2025-01-01')).toBe(true)
    expect(validDateRange('2024-01-01', '2025-01-02')).toBe(false)
    expect(validDateRange('2026-02-30', '2026-03-02')).toBe(false)
    expect(validDateRange('2026-03-07', '2026-03-07')).toBe(false)
    expect(utcRefreshRange(query.start_date, query.end_date)).toEqual({
      requested_start: '2026-03-07T00:00:00Z', requested_end: '2026-03-10T00:00:00Z',
    })
  })

  it('displays all timestamp precision levels and safe links', () => {
    expect(formatEconomicTimestamp(EVENT.scheduled)).toBe('2026-12-15 (date only)')
    expect(formatEconomicTimestamp(EVENT.released)).toBe('2026-12-30 12:00 UTC (minute)')
    expect(formatEconomicTimestamp(PROVENANCE_TIME())).toBe('2026-12-30 12:00:00 UTC')
    expect(formatEconomicTimestamp({ at: null, date: null, precision: 'unknown' })).toContain('unknown precision')
    expect(safeExternalUrl('javascript:alert(1)')).toBeNull()
    expect(safeExternalUrl('https://user:pass@example.com')).toBeNull()
    expect(safeExternalUrl('https://example.com')).toBe('https://example.com/')
    expect(formatObservation(OBSERVATION)).toBe('3.250000000000000001%')
  })
})

// Kumukuha ng synthetic publication timestamp para sa precision test.
function PROVENANCE_TIME() { return EVENT.provenance.published }

