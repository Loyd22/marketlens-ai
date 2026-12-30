import { useEffect, useRef, useState } from 'react'
import {
  EconomicApiError, fetchActiveEconomicRefresh, fetchEconomicRefreshStatus,
  fetchLatestEconomicRefresh, isActive, registerEconomicRefresh,
} from '../services/economicContextApi'
import type { RefreshRequest, RefreshSnapshot } from '../types/economicContext'

type Intent = { operationId?: number; sequence: number }
type Monitor = { intent: Intent; snapshot: RefreshSnapshot | null; error: string | null }
const POLL_MS = 3000

// Nagbibigay ng ligtas na error message.
function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : 'Economic refresh request failed.'
}

// Namamahala sa discovery, registration, reconciliation, at serial polling.
export function useEconomicRefresh(onTerminal: () => void) {
  const [intent, setIntent] = useState<Intent>({ sequence: 0 })
  const [monitor, setMonitor] = useState<Monitor | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const submissionRef = useRef<AbortController | null>(null)
  const terminalRef = useRef<number | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout> | undefined
    let last: RefreshSnapshot | null = null
    let trackedId = intent.operationId

    // Nagre-reload ng stored data nang isang beses sa bawat terminal operation.
    function publish(snapshot: RefreshSnapshot | null) {
      if (controller.signal.aborted) return
      last = snapshot
      trackedId = snapshot?.operation_id
      setMonitor({ intent, snapshot, error: null })
      if (snapshot && !isActive(snapshot.status) && terminalRef.current !== snapshot.operation_id) {
        terminalRef.current = snapshot.operation_id
        onTerminal()
      }
    }

    // Inuuna ang active lookup, saka ang latest; walang magkasabay na polling request.
    async function check() {
      try {
        const signal = controller.signal
        let snapshot = trackedId !== undefined
          ? await fetchEconomicRefreshStatus(trackedId, signal)
          : await fetchActiveEconomicRefresh(signal)
        if (signal.aborted) return
        if (trackedId === undefined && snapshot === null) snapshot = await fetchLatestEconomicRefresh(signal)
        if (signal.aborted) return
        publish(snapshot)
        if (snapshot && isActive(snapshot.status)) timer = setTimeout(() => { void check() }, POLL_MS)
      } catch (error) {
        if (controller.signal.aborted) return
        setMonitor({ intent, snapshot: last, error: errorMessage(error) })
        // Kapag may kilalang active operation, ligtas ulitin ang GET status.
        if (trackedId !== undefined) timer = setTimeout(() => { void check() }, POLL_MS)
      }
    }

    void check()
    return () => {
      controller.abort()
      clearTimeout(timer)
    }
  }, [intent, onTerminal])

  // Kinakansela ang registration kapag umalis sa workspace.
  useEffect(() => () => {
    submissionRef.current?.abort()
    submissionRef.current = null
  }, [])

  const current = monitor?.intent === intent ? monitor : null
  const snapshot = current?.snapshot ?? null
  const checking = current === null
  const canSubmit = !checking && !current?.error && !submitting && (!snapshot || !isActive(snapshot.status))

  // Nagsisimula ng bagong discovery o status check sa manual retry.
  function retry() {
    setIntent(previous => ({ sequence: previous.sequence + 1 }))
  }

  // Nagrerehistro nang isang beses; lahat ng failure ay sinusundan ng reconciliation.
  async function submit(body: RefreshRequest) {
    if (!canSubmit || submissionRef.current) return
    const controller = new AbortController()
    submissionRef.current = controller
    setSubmitting(true)
    setNotice(null)
    try {
      const result = await registerEconomicRefresh(body, controller.signal)
      if (controller.signal.aborted) return
      setNotice(result.created ? `Registered new operation #${result.operation_id} (HTTP 201).`
        : `Reused existing operation #${result.operation_id} (HTTP 200).`)
      setIntent(previous => ({ operationId: result.operation_id, sequence: previous.sequence + 1 }))
    } catch (error) {
      if (controller.signal.aborted) return
      const status = error instanceof EconomicApiError ? error.status : undefined
      const message = errorMessage(error)
      setNotice(status === 422 ? message : message + ' Checking active and latest operations.')
      // Kahit nawala ang POST response, GET discovery muna bago muling mag-submit.
      setIntent(previous => ({ sequence: previous.sequence + 1 }))
    } finally {
      if (submissionRef.current === controller) {
        submissionRef.current = null
        setSubmitting(false)
      }
    }
  }

  return { snapshot, checking, submitting, canSubmit, notice, error: current?.error ?? null, retry, submit }
}

