import { act, cleanup, renderHook, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useEconomicRefresh } from './useEconomicRefresh'
import { json, operation, RANGE } from '../test/economicFixtures'

afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals() })

describe('economic refresh monitoring', () => {
  it('restores active operation, polls sequentially and stops at terminal status', async () => {
    const terminal = vi.fn()
    const fetch = vi.fn().mockResolvedValueOnce(json(operation('retry_wait')))
      .mockResolvedValueOnce(json(operation('partial')))
    vi.stubGlobal('fetch', fetch)
    const { result } = renderHook(() => useEconomicRefresh(terminal))
    await waitFor(() => expect(result.current.snapshot?.status).toBe('retry_wait'))
    expect(result.current.canSubmit).toBe(false)
    await waitFor(() => expect(result.current.snapshot?.status).toBe('partial'), { timeout: 4500 })
    expect(terminal).toHaveBeenCalledTimes(1)
    expect(result.current.canSubmit).toBe(true)
    expect(fetch).toHaveBeenCalledTimes(2)
    expect(fetch.mock.calls[1][0]).toMatch(/\/refresh-operations\/7$/)
  }, 7000)

  it('reconciles lost POST response and blocks duplicate submits', async () => {
    const fetch = vi.fn().mockResolvedValueOnce(json(null)).mockResolvedValueOnce(json(null))
      .mockRejectedValueOnce(new TypeError('offline')).mockResolvedValueOnce(json(operation('running')))
    vi.stubGlobal('fetch', fetch)
    const terminal = vi.fn()
    const { result } = renderHook(() => useEconomicRefresh(terminal))
    await waitFor(() => expect(result.current.canSubmit).toBe(true))
    await act(async () => { await Promise.all([result.current.submit(RANGE), result.current.submit(RANGE)]) })
    await waitFor(() => expect(result.current.snapshot?.status).toBe('running'))
    expect(result.current.canSubmit).toBe(false)
    expect(fetch.mock.calls.filter(call => call[1].method === 'POST')).toHaveLength(1)
    expect(fetch.mock.calls[3][0]).toMatch(/\/active$/)
  })

  it('discovers conflicting operation and restores latest if no active operation exists', async () => {
    const terminal = vi.fn()
    const fetch = vi.fn().mockResolvedValueOnce(json(null)).mockResolvedValueOnce(json(operation('completed')))
      .mockResolvedValueOnce(json({}, 409)).mockResolvedValueOnce(json(operation('running')))
    vi.stubGlobal('fetch', fetch)
    const { result } = renderHook(() => useEconomicRefresh(terminal))
    await waitFor(() => expect(result.current.canSubmit).toBe(true))
    expect(result.current.snapshot?.status).toBe('completed')
    await act(async () => { await result.current.submit(RANGE) })
    await waitFor(() => expect(result.current.snapshot?.status).toBe('running'))
    expect(result.current.notice).toContain('conflicting')
    expect(result.current.canSubmit).toBe(false)
  })

  it('aborts discovery on unmount and does not start a second lookup', async () => {
    let resolve!: (response: Response) => void
    const fetch = vi.fn().mockImplementation(() => new Promise<Response>(done => { resolve = done }))
    vi.stubGlobal('fetch', fetch)
    const onTerminal = vi.fn()
    const { unmount } = renderHook(() => useEconomicRefresh(onTerminal))
    const signal = fetch.mock.calls[0][1].signal as AbortSignal
    unmount()
    expect(signal.aborted).toBe(true)
    await act(async () => resolve(json(operation('completed'))))
    expect(onTerminal).not.toHaveBeenCalled()
    expect(fetch).toHaveBeenCalledTimes(1)
  })

  it('never overlaps slow polling requests and stops polling failed terminal results', async () => {
    vi.useFakeTimers()
    let resolvePoll!: (response: Response) => void
    const fetch = vi.fn().mockResolvedValueOnce(json(operation('running')))
      .mockImplementationOnce(() => new Promise<Response>(resolve => { resolvePoll = resolve }))
    vi.stubGlobal('fetch', fetch)
    const terminal = vi.fn()
    const { result } = renderHook(() => useEconomicRefresh(terminal))
    await act(async () => {})
    expect(result.current.snapshot?.status).toBe('running')
    await act(async () => { await vi.advanceTimersByTimeAsync(3000) })
    expect(fetch).toHaveBeenCalledTimes(2)
    await act(async () => { await vi.advanceTimersByTimeAsync(9000) })
    expect(fetch).toHaveBeenCalledTimes(2)
    await act(async () => resolvePoll(json(operation('failed'))))
    expect(result.current.snapshot?.status).toBe('failed')
    expect(terminal).toHaveBeenCalledTimes(1)
    await act(async () => { await vi.advanceTimersByTimeAsync(9000) })
    expect(fetch).toHaveBeenCalledTimes(2)
  })

  it('reports a reused registration and retrieves the returned operation identity', async () => {
    const fetch = vi.fn().mockResolvedValueOnce(json(null)).mockResolvedValueOnce(json(null))
      .mockResolvedValueOnce(json({ operation_id: 7, created: false, status: 'pending', unit_ids: [8] }))
      .mockResolvedValueOnce(json(operation('pending')))
    vi.stubGlobal('fetch', fetch)
    const terminal = vi.fn()
    const { result } = renderHook(() => useEconomicRefresh(terminal))
    await waitFor(() => expect(result.current.canSubmit).toBe(true))
    await act(async () => { await result.current.submit(RANGE) })
    await waitFor(() => expect(result.current.snapshot?.status).toBe('pending'))
    expect(result.current.notice).toContain('HTTP 200')
    expect(fetch.mock.calls[3][0]).toMatch(/\/refresh-operations\/7$/)
  })

  it('blocks registration when discovery is unavailable until successful retry', async () => {
    const fetch = vi.fn().mockResolvedValueOnce(json({}, 503))
      .mockResolvedValueOnce(json(null)).mockResolvedValueOnce(json(null))
    vi.stubGlobal('fetch', fetch)
    const terminal = vi.fn()
    const { result } = renderHook(() => useEconomicRefresh(terminal))
    await waitFor(() => expect(result.current.error).toContain('unavailable'))
    expect(result.current.canSubmit).toBe(false)
    act(() => result.current.retry())
    await waitFor(() => expect(result.current.canSubmit).toBe(true))
  })
})

