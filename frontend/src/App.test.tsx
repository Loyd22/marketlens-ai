import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { DETAIL, EVENT, json, NEWS, NOW, OBSERVATION, operation, page, SOURCE } from './test/economicFixtures'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

// Sumasagot lamang sa synthetic frontend API requests.
function mockApi(url: string) {
  const parsed = new URL(url)
  const path = parsed.pathname
  const offset = Number(parsed.searchParams.get('offset') ?? 0)
  if (path.endsWith('/series')) return json([])
  if (path.endsWith('/sources')) return json({ snapshot_at: NOW, sources: [SOURCE] })
  if (path.endsWith('/events')) return json(page(offset ? [] : [EVENT], 20, offset, offset === 0))
  if (path.endsWith('/events/1')) return json(DETAIL)
  if (path.endsWith('/events/1/versions')) return json(page([EVENT]))
  if (path.endsWith('/observations/3/versions')) return json(page([OBSERVATION]))
  if (path.endsWith('/news')) return json(page([NEWS]))
  if (path.endsWith('/active') || path.endsWith('/latest')) return json(null)
  throw new Error('Unexpected URL ' + url)
}

describe('MarketLens workspace', () => {
  it('displays publication evidence separately when schedule and release are unknown', async () => {
    const event = {
      ...EVENT,
      scheduled: { at: null, date: null, precision: 'unknown' },
      released: { at: null, date: null, precision: 'unknown' },
    }
    vi.stubGlobal('fetch', vi.fn(async (url: string) =>
      new URL(url).pathname.endsWith('/events') ? json(page([event])) : mockApi(url)
    ))
    render(<App />)
    fireEvent.click(screen.getByRole('button', { name: 'Research' }))
    const calendar = screen.getByRole('region', { name: 'Economic calendar' })
    await within(calendar).findByRole('button', { name: EVENT.title })
    expect(within(calendar).getByText('Published 2026-12-30 12:00:00 UTC')).toBeInTheDocument()
    expect(within(calendar).getAllByText('Not available (unknown precision)')).toHaveLength(2)
  })

  it('opens research from Markets, displays provider history, observations, revisions and safe news', async () => {
    vi.stubGlobal('fetch', vi.fn(async url => mockApi(url)))
    render(<App />)
    expect(screen.getByRole('heading', { name: 'Economic Events' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Open Research Center' }))
    expect(screen.getByRole('heading', { name: 'Research Center' })).toBeInTheDocument()
    expect(await screen.findByText('Unavailable', { exact: true })).toBeInTheDocument()
    expect(screen.getByText('provider_access_denied')).toBeInTheDocument()
    fireEvent.click(await screen.findByRole('button', { name: EVENT.title }))
    expect(await screen.findByText('3.250000000000000001%')).toBeInTheDocument()
    const detail = screen.getByRole('region', { name: 'Event details' })
    expect(within(detail).getAllByText('Not available').length).toBeGreaterThanOrEqual(2)
    fireEvent.click(within(detail).getByRole('button', { name: 'Revisions' }))
    expect(await screen.findByRole('region', { name: 'Observation revision history' })).toBeInTheDocument()
    expect(await screen.findByText(NEWS.description!)).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: NEWS.headline })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Markets' }))
    expect(screen.getByRole('heading', { name: 'Economic Events' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Research Center' })).not.toBeInTheDocument()
  })

  it('filters and paginates the calendar using the server, including inactive providers', async () => {
    const fetch = vi.fn(async url => mockApi(url))
    vi.stubGlobal('fetch', fetch)
    render(<App />)
    fireEvent.click(screen.getByRole('button', { name: 'Research' }))
    await screen.findByRole('button', { name: EVENT.title })
    const calendar = screen.getByRole('region', { name: 'Economic calendar' })
    fireEvent.click(within(calendar).getByRole('button', { name: 'Next' }))
    expect(await within(calendar).findByText('No stored events match these filters.')).toBeInTheDocument()
    fireEvent.change(within(calendar).getByLabelText('Calendar provider'), { target: { value: SOURCE.provider_code } })
    await within(calendar).findByRole('button', { name: EVENT.title })
    const urls = fetch.mock.calls.map(([url]) => new URL(url))
    expect(urls.some(url => url.pathname.endsWith('/events') && url.searchParams.get('offset') === '20')).toBe(true)
    expect(urls.some(url => url.pathname.endsWith('/events') && url.searchParams.get('offset') === '0' && url.searchParams.get('provider_code') === SOURCE.provider_code)).toBe(true)
  })

  it('shows independently recoverable loading, empty and error states', async () => {
    const fetch = vi.fn(async url => {
      if (url.endsWith('/sources')) return json({}, 503)
      if (new URL(url).pathname.endsWith('/news')) return json(page([]))
      return mockApi(url)
    })
    vi.stubGlobal('fetch', fetch)
    render(<App />)
    fireEvent.click(screen.getByRole('button', { name: 'Research' }))
    expect(screen.getAllByText(/Loading stored data/).length).toBeGreaterThan(0)
    expect(await screen.findByText(/Economic context is currently unavailable/)).toBeInTheDocument()
    expect(await screen.findByText('No stored news matches these filters.')).toBeInTheDocument()
    expect(await screen.findByRole('button', { name: EVENT.title })).toBeInTheDocument()
    fireEvent.click(within(screen.getByRole('region', { name: 'Economic providers' })).getByRole('button', { name: 'Retry request' }))
    await waitFor(() => expect(fetch.mock.calls.filter(([url]) => url.endsWith('/sources'))).toHaveLength(2))
  })

  it('registers a refresh and reloads stored data when a terminal result arrives', async () => {
    const fetch = vi.fn(async (url: string, options: RequestInit) => {
      if (options.method === 'POST' && url.endsWith('/refresh-operations')) {
        return json({ operation_id: 7, created: true, status: 'pending', unit_ids: [8] }, 201)
      }
      if (url.endsWith('/refresh-operations/7')) return json(operation('completed'))
      return mockApi(url)
    })
    vi.stubGlobal('fetch', fetch)
    render(<App />)
    fireEvent.click(screen.getByRole('button', { name: 'Research' }))
    const register = screen.getByRole('button', { name: 'Register refresh' })
    await waitFor(() => expect(register).toBeEnabled())
    await screen.findByRole('button', { name: EVENT.title })
    fireEvent.click(register)
    expect(await screen.findByText(/Registered new operation #7/)).toBeInTheDocument()
    await waitFor(() => {
      for (const path of ['/sources', '/events', '/news']) {
        expect(fetch.mock.calls.filter(([url]) => new URL(url).pathname.endsWith(path))).toHaveLength(2)
      }
    })
    expect(fetch.mock.calls.filter(([, options]) => options.method === 'POST')).toHaveLength(1)
  })

  it('serializes news date and category filters and resets the news page', async () => {
    const fetch = vi.fn(async (url: string) => {
      const parsed = new URL(url)
      if (parsed.pathname.endsWith('/news')) {
        const offset = Number(parsed.searchParams.get('offset'))
        return json(page(offset ? [] : [NEWS], 20, offset, offset === 0))
      }
      return mockApi(url)
    })
    vi.stubGlobal('fetch', fetch)
    render(<App />)
    fireEvent.click(screen.getByRole('button', { name: 'Research' }))
    const news = screen.getByRole('region', { name: 'Economic news' })
    await within(news).findByText(NEWS.headline)
    fireEvent.click(within(news).getByRole('button', { name: 'Next' }))
    await within(news).findByText('No stored news matches these filters.')
    fireEvent.change(within(news).getByLabelText('News category'), { target: { value: NEWS.category } })
    await within(news).findByText(NEWS.headline)
    fireEvent.change(within(news).getByLabelText('News start (ET)'), { target: { value: '2026-12-01' } })
    await waitFor(() => expect(fetch.mock.calls.some(([url]) => {
      const params = new URL(url).searchParams
      return params.get('category') === NEWS.category && params.get('offset') === '0' && params.get('start_date') === '2026-12-01'
    })).toBe(true))
  })
})
