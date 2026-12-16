
import { useEffect, useMemo, useRef, useState } from 'react'

import {
  fetchActiveHistoricalRefresh,
  fetchHistoricalRefreshStatus,
  registerHistoricalRefresh,
} from '../../services/historicalRefreshApi'

import type {
  RefreshSnapshot,
  RegisteredRefresh,
} from '../../services/historicalRefreshApi'

import { MarketDataApiError } from '../../services/marketDataApi'
import type { Timeframe } from '../../types/marketData'


// Dine-define ang data at callback na kailangan ng refresh panel.
interface HistoricalRefreshPanelProps {
  seriesId: number
  timeframe: Timeframe
  onCompleted: () => void
}


// Dine-define ang possible status ng restored active operation.
type RestoredStatus = 'pending' | 'running' | 'paused'


const POLL_INTERVAL_MS = 3000


// Kinukuha ang YYYY-MM-DD date gamit ang UTC, hindi local timezone.
function toUtcDateString(date: Date): string {
  return date.toISOString().slice(0, 10)
}


// Nagbibigay ng default na pitong araw na historical interval.
function getDefaultRange(): { start: string; end: string } {
  const now = new Date()

  const end = new Date(Date.UTC(
    now.getUTCFullYear(),
    now.getUTCMonth(),
    now.getUTCDate(),
  ))

  const start = new Date(end.getTime() - 7 * 86_400_000)

  return {
    start: toUtcDateString(start),
    end: toUtcDateString(end),
  }
}


// Ginagawang madaling basahin ang mga unexpected error.
function describeError(error: unknown): string {
  return error instanceof Error
    ? error.message
    : 'An unexpected historical refresh error occurred.'
}


// Nire-reset ang panel kapag nagbago ang financial series o timeframe.
export function HistoricalRefreshPanel(
  props: HistoricalRefreshPanelProps,
) {
  return (
    <HistoricalRefreshPanelContent
      key={`${props.seriesId}:${props.timeframe}`}
      {...props}
    />
  )
}


// Namamahala sa registration, restoration, at monitoring ng download.
function HistoricalRefreshPanelContent({
  seriesId,
  timeframe,
  onCompleted,
}: HistoricalRefreshPanelProps) {

  const defaults = useMemo(() => getDefaultRange(), [])

  // Date range state.
  const [start, setStart] = useState(defaults.start)
  const [end, setEnd] = useState(defaults.end)

  // Registration at operation state.
  const [registering, setRegistering] = useState(false)
  const [operation, setOperation] =
    useState<RegisteredRefresh | null>(null)

  const [snapshot, setSnapshot] =
    useState<RefreshSnapshot | null>(null)

  // Error at monitoring state.
  const [error, setError] = useState<string | null>(null)
  const [monitorError, setMonitorError] =
    useState<string | null>(null)

  const [monitorRevision, setMonitorRevision] = useState(0)

  // Restoration state para mahanap ang existing operation.
  const [restoring, setRestoring] = useState(true)
  const [restorationRevision, setRestorationRevision] =
    useState(0)

  const [restoredStatus, setRestoredStatus] =
    useState<RestoredStatus | null>(null)

  // Binablock ang registration kapag hindi ma-check ang database.
  const [discoveryFailed, setDiscoveryFailed] = useState(false)

  // References para sa request cancellation at duplicate protection.
  const registrationController =
    useRef<AbortController | null>(null)

  const registrationPending = useRef(false)
  const completedOperation = useRef<number | null>(null)
  const onCompletedRef = useRef(onCompleted)


  // Pinapanatiling updated ang callback nang hindi nirereset ang polling.
  useEffect(() => {
    onCompletedRef.current = onCompleted
  }, [onCompleted])


  // Kinakansela ang registration request kapag na-unmount ang component.
  useEffect(() => {
    return () => {
      registrationController.current?.abort()
    }
  }, [])


  // Kinukuha ang pinakabagong available status ng operation.
  const activeStatus =
    snapshot?.status ??
    restoredStatus ??
    operation?.status ??
    null

  const isActive =
    activeStatus === 'pending' ||
    activeStatus === 'running'


  // Nire-reject ang invalid dates bago tumawag sa FastAPI.
  function validateRange(): string | null {
    if (!start || !end) {
      return 'Select both UTC dates.'
    }

    const startTime = Date.parse(`${start}T00:00:00Z`)
    const endTime = Date.parse(`${end}T00:00:00Z`)
    const days = (endTime - startTime) / 86_400_000
    const today = toUtcDateString(new Date())

    if (!Number.isFinite(days) || days < 1 || days > 7) {
      return 'Choose a range between 1 and 7 days.'
    }

    if (end > today) {
      return 'Historical end date cannot be in the future.'
    }

    return null
  }


  // Hinahanap ang existing operation kapag binuksan o ni-reload ang panel.
  useEffect(() => {
    const controller = new AbortController()

    // Kinukuha at ibinabalik sa React state ang existing operation.
    async function restoreActiveOperation() {
      setRestoring(true)

      try {
        const active = await fetchActiveHistoricalRefresh(
          seriesId,
          timeframe,
          controller.signal,
        )

        if (controller.signal.aborted) return

        // Successful ang lookup, may existing operation man o wala.
        setDiscoveryFailed(false)
        setSnapshot(null)
        setMonitorError(null)

        if (active) {
          // Ibinabalik ang operation identity para sa status monitoring.
          setOperation({
            operation_id: active.operation_id,
            series_id: active.series_id,
            timeframe: active.timeframe,
            status: 'pending',
            execution_started: false,
          })

          // Hiwalay na itinatago ang tunay na restored status.
          setRestoredStatus(active.status)

        } else {
          // Walang existing operation kaya nililinis ang lumang state.
          setOperation(null)
          setRestoredStatus(null)
        }

        setError(null)

      } catch (caught) {
        if (!controller.signal.aborted) {
          // Fail closed: hindi muna papayagan ang bagong registration.
          setDiscoveryFailed(true)

          setError(
            `Could not restore historical operation: ${describeError(caught)}`,
          )
        }

      } finally {
        if (!controller.signal.aborted) {
          setRestoring(false)
        }
      }
    }

    void restoreActiveOperation()

    // Kinakansela ang lookup kapag na-unmount o nagbago ang dependencies.
    return () => controller.abort()

  }, [seriesId, timeframe, restorationRevision])


  // Nagrerehistro ng pending operation sa backend sa isang click.
  async function handleRegister() {

    // Pinipigilan ang registration habang may existing operation
    // o hindi pa matagumpay ang database lookup.
    if (
      restoring ||
      discoveryFailed ||
      registrationPending.current ||
      isActive ||
      operation
    ) {
      return
    }

    const validationError = validateRange()

    if (validationError) {
      setError(validationError)
      return
    }

    const controller = new AbortController()

    registrationController.current = controller
    registrationPending.current = true

    setRegistering(true)
    setError(null)
    setMonitorError(null)

    try {
      const registered = await registerHistoricalRefresh(
        {
          series_id: seriesId,
          timeframe,
          start,
          end,
        },
        controller.signal,
      )

      if (controller.signal.aborted) return

      // Ang response ay operation ID, hindi downloaded candles.
      setSnapshot(null)
      setRestoredStatus(null)
      setOperation(registered)

      setMonitorRevision((value) => value + 1)

    } catch (caught) {
      if (!controller.signal.aborted) {

        if (
          caught instanceof MarketDataApiError &&
          caught.status === 409
        ) {
          // Hinahanap ang existing operation sa halip na ulitin ang POST.
          setError(
            'An active refresh exists. Checking its status…',
          )

          setRestoring(true)
          setRestorationRevision((value) => value + 1)

        } else {
          setError(describeError(caught))
        }
      }

    } finally {
      if (registrationController.current === controller) {
        registrationController.current = null
        registrationPending.current = false
        setRegistering(false)
      }
    }
  }


  // Paulit-ulit na binabasa ang status habang pending o running ang job.
  useEffect(() => {
    if (!operation || restoring) return

    const status =
      snapshot?.status ??
      restoredStatus ??
      operation.status

    // Hindi na kailangan ng continuous polling sa mga status na ito.
    if (
      status === 'completed' ||
      status === 'partial' ||
      status === 'failed' ||
      status === 'paused'
    ) {
      return
    }

    const controller = new AbortController()
    const operationId = operation.operation_id

    let timer: ReturnType<typeof setTimeout> | undefined

    // Kinukuha ang latest status ng kasalukuyang operation.
    async function checkStatus() {
      try {
        const current = await fetchHistoricalRefreshStatus(
          operationId,
          controller.signal,
        )

        if (controller.signal.aborted) return

        setSnapshot(current)
        setMonitorError(null)

        // Isang beses lang nire-reload ang chart kapag completed ang job.
        if (
          current.status === 'completed' &&
          completedOperation.current !== current.operation_id
        ) {
          completedOperation.current = current.operation_id

          onCompletedRef.current()
        }

        // Mag-check ulit pagkatapos ng tatlong segundo kung active pa.
        if (
          current.status === 'pending' ||
          current.status === 'running'
        ) {
          timer = setTimeout(checkStatus, POLL_INTERVAL_MS)
        }

      } catch (caught) {
        if (!controller.signal.aborted) {
          setMonitorError(describeError(caught))
        }
      }
    }

    void checkStatus()

    // Kinakansela ang request at timer kapag hindi na kailangan.
    return () => {
      controller.abort()

      if (timer !== undefined) {
        clearTimeout(timer)
      }
    }

  }, [
    operation,
    monitorRevision,
    snapshot?.status,
    restoredStatus,
    restoring,
  ])


  // Muling sinusubukan ang monitoring nang hindi gumagawa ng bagong job.
  function retryMonitoring() {
    setMonitorError(null)
    setMonitorRevision((value) => value + 1)
  }


  // Muling hinahanap ang existing operation kapag nabigo ang lookup.
  function retryRestoration() {
    setError(null)
    setRestoring(true)
    setRestorationRevision((value) => value + 1)
  }


  // Nililinis ang terminal operation at naghahanap muna ng ibang active job.
  function prepareNewRefresh() {
    if (
      registering ||
      restoring ||
      isActive ||
      !operation ||
      !['completed', 'failed', 'partial'].includes(
        activeStatus ?? '',
      )
    ) {
      return
    }

    setOperation(null)
    setSnapshot(null)
    setRestoredStatus(null)
    setError(null)
    setMonitorError(null)

    // Siguraduhing walang ibang active operation bago ang bagong request.
    setRestoring(true)
    setRestorationRevision((value) => value + 1)
  }


  // Nagpapakita ng refresh controls, operation status, at error messages.
  return (
    <section
      className="historical-refresh"
      aria-label="Historical data refresh"
    >
      <div className="historical-refresh-heading">
        <div>
          <strong>Update Historical Data</strong>

          <p>
            Download historical {timeframe} candles
            for the selected series.
          </p>
        </div>

        <span className="historical-refresh-mode">
          UTC · HISTORICAL
        </span>
      </div>


      <div className="historical-refresh-controls">

        <label>
          Start date

          <input
            type="date"
            value={start}
            onChange={(event) => setStart(event.target.value)}
            disabled={
              restoring ||
              registering ||
              operation !== null
            }
          />
        </label>


        <label>
          End date (exclusive)

          <input
            type="date"
            value={end}
            onChange={(event) => setEnd(event.target.value)}
            disabled={
              restoring ||
              registering ||
              operation !== null
            }
          />
        </label>


        <button
          type="button"
          className="historical-refresh-button"
          onClick={() => { void handleRegister() }}
          disabled={
            restoring ||
            discoveryFailed ||
            registering ||
            isActive ||
            operation !== null
          }
        >
          {restoring
            ? 'Checking operations…'
            : registering
              ? 'Registering…'
              : operation
                ? 'Operation already registered'
                : 'Update Historical Data'}
        </button>


        {/* Pinapayagan ang bagong request pagkatapos ng terminal job. */}
        {operation &&
          ['completed', 'failed', 'partial'].includes(
            activeStatus ?? '',
          ) && (
            <button
              type="button"
              className="historical-refresh-button"
              onClick={prepareNewRefresh}
              disabled={restoring || registering}
            >
              New Refresh
            </button>
          )}


        {/* Muling sinusubukan ang lookup kapag hindi available ang backend. */}
        {discoveryFailed && (
          <button
            type="button"
            className="historical-refresh-button"
            onClick={retryRestoration}
            disabled={restoring || registering}
          >
            Retry operation check
          </button>
        )}

      </div>


      <div
        className="historical-refresh-feedback"
        aria-live="polite"
      >

        {restoring && (
          <p>Checking for existing historical operations.</p>
        )}


        {operation && (
          <p>
            Operation #{operation.operation_id} ·{' '}
            <strong>{activeStatus}</strong>
          </p>
        )}


        {activeStatus === 'pending' && (
          <p>
            Waiting for the local historical downloader worker.
          </p>
        )}


        {activeStatus === 'running' && (
          <p>Downloading and saving historical candles.</p>
        )}


        {activeStatus === 'completed' && (
          <p>
            Download completed. Chart refresh requested.
          </p>
        )}


        {activeStatus === 'partial' && (
          <p>
            Download partially completed.
            Review the operation before retrying.
          </p>
        )}


        {activeStatus === 'paused' && (
          <p>
            Operation paused. Recovery requires separate review.
          </p>
        )}


        {activeStatus === 'failed' && (
          <p>
            Download failed. Review its saved operation status.
          </p>
        )}


        {error && (
          <p role="alert">{error}</p>
        )}


        {monitorError && (
          <p role="alert">
            Status unavailable: {monitorError}{' '}

            <button
              type="button"
              onClick={retryMonitoring}
            >
              Retry status check
            </button>
          </p>
        )}

      </div>
    </section>
  )
}
