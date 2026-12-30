import { act, cleanup, renderHook, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { useEconomicEvents } from './useEconomicContext'
import { EVENT, json, page } from '../test/economicFixtures'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

it('aborts obsolete filters and ignores responses even when fetch ignores cancellation', async () => {
  let resolveOld!: (response: Response) => void
  const fetch = vi.fn().mockImplementationOnce(() => new Promise<Response>(resolve => { resolveOld = resolve }))
    .mockResolvedValueOnce(json(page([])))
  vi.stubGlobal('fetch', fetch)
  const { result, unmount } = renderHook(() => useEconomicEvents(0))
  const signal = fetch.mock.calls[0][1].signal as AbortSignal
  act(() => result.current.filter({ status: 'cancelled' }))
  expect(signal.aborted).toBe(true)
  await waitFor(() => expect(result.current.state.status).toBe('success'))
  await act(async () => resolveOld(json(page([EVENT]))))
  expect(result.current.state).toMatchObject({ status: 'success', data: { items: [] } })
  const nextSignal = fetch.mock.calls[1][1].signal as AbortSignal
  unmount()
  expect(nextSignal.aborted).toBe(true)
})

