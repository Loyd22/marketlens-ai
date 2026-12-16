
import type { Timeframe } from '../types/marketData'
import { MarketDataApiError } from './marketDataApi'

// Ito ang mga posibleng status ng historical download operation.
export type RefreshStatus =
  | 'pending'
  | 'running'
  | 'paused'
  | 'completed'
  | 'partial'
  | 'failed'

export interface RefreshRequest {
  series_id: number
  timeframe: Timeframe
  start: string
  end: string
}

// Ito ang response matapos ma-register ang bagong operation.
export interface RegisteredRefresh {
  operation_id: number
  series_id: number
  timeframe: Timeframe
  status: 'pending'
  execution_started: false
}

// Minimal fields na kailangan upang ma-monitor ang operation.
export interface RefreshSnapshot {
  operation_id: number
  status: RefreshStatus
}

const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000'
).replace(/\/+$/, '')

const OPERATIONS_PATH =
  '/api/v1/market-data/ingestion-operations'

const STATUSES: RefreshStatus[] = [
  'pending', 'running', 'paused', 'completed', 'partial', 'failed',
]

// Sinusuri kung JSON object ang ibinalik ng backend.
function isRecord(value: unknown): value is Record<string, unknown> {
  return (
    typeof value === 'object' &&
    value !== null &&
    !Array.isArray(value)
  )
}

// Tinitiyak na valid at kilalang status ang ibinalik ng API.
function isRefreshStatus(value: unknown): value is RefreshStatus {
  return STATUSES.includes(value as RefreshStatus)
}

// Kinukuha ang JSON response at ginagawang malinaw ang HTTP errors.
async function readJson(response: Response): Promise<unknown> {
  if (!response.ok) {
    if (response.status === 409) {
      throw new MarketDataApiError(
        'An overlapping refresh operation already exists.',
        409,
      )
    }

    if (response.status === 422) {
      throw new MarketDataApiError(
        'Invalid series, timeframe, or UTC date range.',
        422,
      )
    }

    throw new MarketDataApiError(
      `Historical refresh request failed (HTTP ${response.status}).`,
      response.status,
    )
  }

  try {
    return await response.json() as unknown
  } catch {
    throw new MarketDataApiError(
      'Historical refresh API returned invalid JSON.',
    )
  }
}

// Nagrerehistro ng download request; hindi ito nagda-download ng candles.
export async function registerHistoricalRefresh(
  request: RefreshRequest,
  signal?: AbortSignal,
): Promise<RegisteredRefresh> {
  let response: Response

  try {
    response = await fetch(`${API_BASE_URL}${OPERATIONS_PATH}`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Accept: 'application/json',
      },
      body: JSON.stringify(request),
      signal,
    })
  } catch (error) {
    if (signal?.aborted) throw error

    // Hindi siguradong failed ang registration kapag naputol ang network.
    throw new MarketDataApiError(
      'Connection lost. Check operation history before trying again.',
    )
  }

  const data = await readJson(response)

  // Pinipigilan ang malformed response bago ilagay sa React state.
  if (
    !isRecord(data) ||
    !Number.isSafeInteger(data.operation_id) ||
    Number(data.operation_id) <= 0 ||
    data.series_id !== request.series_id ||
    data.timeframe !== request.timeframe ||
    data.status !== 'pending' ||
    data.execution_started !== false
  ) {
    throw new MarketDataApiError(
      'Historical refresh registration response is invalid.',
    )
  }

  return data as unknown as RegisteredRefresh
}

// Binabasa ang kasalukuyang status ng isang registered operation.
export async function fetchHistoricalRefreshStatus(
  operationId: number,
  signal?: AbortSignal,
): Promise<RefreshSnapshot> {
  if (!Number.isSafeInteger(operationId) || operationId <= 0) {
    throw new MarketDataApiError('Invalid operation ID.')
  }

  let response: Response

  try {
    response = await fetch(
      `${API_BASE_URL}${OPERATIONS_PATH}/${operationId}`,
      {
        method: 'GET',
        headers: { Accept: 'application/json' },
        cache: 'no-store',
        signal,
      },
    )
  } catch (error) {
    if (signal?.aborted) throw error

    throw new MarketDataApiError(
      'Cannot connect to the historical refresh status API.',
    )
  }

  const data = await readJson(response)

  if (
    !isRecord(data) ||
    data.operation_id !== operationId ||
    !isRefreshStatus(data.status)
  ) {
    throw new MarketDataApiError(
      'Historical refresh status response is invalid.',
    )
  }

  return {
    operation_id: operationId,
    status: data.status,
  }
}


// Ito ang active operation na nakita sa PostgreSQL.
export interface ActiveRefreshOperation {
  operation_id: number
  series_id: number
  timeframe: Timeframe
  status: 'pending' | 'running' | 'paused'
}

// Hinahanap ang pending, running, o paused operation sa backend.
export async function fetchActiveHistoricalRefresh(
  seriesId: number,
  timeframe: Timeframe,
  signal?: AbortSignal,
): Promise<ActiveRefreshOperation | null> {
  if (!Number.isSafeInteger(seriesId) || seriesId <= 0) {
    throw new MarketDataApiError('Invalid financial series ID.')
  }

  const params = new URLSearchParams({
    series_id: String(seriesId),
    timeframe,
  })

  let response: Response

  try {
    // GET lang ito; wala itong ginagawang bagong download.
    response = await fetch(
      `${API_BASE_URL}${OPERATIONS_PATH}/active?${params}`,
      {
        method: 'GET',
        headers: { Accept: 'application/json' },
        cache: 'no-store',
        signal,
      },
    )
  } catch (error) {
    if (signal?.aborted) throw error

    throw new MarketDataApiError(
      'Cannot check existing historical refresh operations.',
    )
  }

  const data = await readJson(response)

  // Normal ang null kapag walang active operation.
  if (data === null) return null

  // Tinitiyak na tumutugma ang result sa napiling series at timeframe.
  if (
    !isRecord(data) ||
    !Number.isSafeInteger(data.operation_id) ||
    Number(data.operation_id) <= 0 ||
    data.series_id !== seriesId ||
    data.timeframe !== timeframe ||
    !['pending', 'running', 'paused'].includes(String(data.status))
  ) {
    throw new MarketDataApiError(
      'Invalid active historical operation response.',
    )
  }

  return data as unknown as ActiveRefreshOperation
}
