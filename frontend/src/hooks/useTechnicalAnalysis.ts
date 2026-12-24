import { useEffect, useMemo, useState } from 'react'

import type {
  CandlePageResponse,
  HistoricalCandle,
} from '../types/marketData'

import type {
  IndicatorRequest,
  TechnicalAnalysisRequest,
  TechnicalAnalysisResponse,
} from '../types/technicalAnalysis'

import {
  fetchTechnicalAnalysis,
} from '../services/technicalAnalysisApi'

import { buildAnalysisRange } from '../utils/analysisRange'

import {
  AnalysisDataMismatchError,
  verifyAnalysisFingerprint,
} from '../utils/analysisFingerprint'

export type TechnicalAnalysisState =
  | { status: 'idle' }
  | { status: 'loading' }
  | {
      status: 'success'
      data: TechnicalAnalysisResponse
    }
  | {
      status: 'error'
      kind: 'mismatch' | 'request'
      message: string
    }

interface TechnicalAnalysisOptions {
  page: CandlePageResponse | null
  indicators: IndicatorRequest[]
  marketStructure: boolean
}

interface ReadyPlan {
  status: 'ready'
  request: TechnicalAnalysisRequest
  candles: HistoricalCandle[]
}

type AnalysisPlan =
  | { status: 'idle' }
  | { status: 'error'; message: string }
  | ReadyPlan

interface SettledAnalysis {
  plan: ReadyPlan
  attempt: number
  state: Extract<
    TechnicalAnalysisState,
    { status: 'success' | 'error' }
  >
}

// Gumagawa ng ligtas na error message para sa interface.
function getErrorMessage(error: unknown): string {
  return error instanceof Error
    ? error.message
    : 'An unexpected technical analysis error occurred.'
}

// Namamahala sa analysis requests, verification, at cancellation.
export function useTechnicalAnalysis({
  page,
  indicators,
  marketStructure,
}: TechnicalAnalysisOptions) {
  const [attempt, setAttempt] = useState(0)

  const [settled, setSettled] =
    useState<SettledAnalysis | null>(null)

  // Binubuo ang request mula sa kasalukuyang chart dataset.
  const plan = useMemo<AnalysisPlan>(() => {
    if (
      !page ||
      page.candles.length === 0 ||
      (indicators.length === 0 && !marketStructure)
    ) {
      return { status: 'idle' }
    }

    try {
      const range = buildAnalysisRange(
        page.candles,
        page.timeframe,
      )

      if (!range) {
        return { status: 'idle' }
      }

      return {
        status: 'ready',
        request: {
          series_id: page.series.id,
          timeframe: page.timeframe,
          start: range.start,
          end: range.end,
          indicators,
          market_structure: marketStructure,
        },
        candles: range.candles,
      }
    } catch (error) {
      return {
        status: 'error',
        message: getErrorMessage(error),
      }
    }
  }, [page, indicators, marketStructure])

  // Nagre-request kapag nagbago ang analysis plan o retry attempt.
  useEffect(() => {
    if (plan.status !== 'ready') {
      return
    }

    const currentPlan = plan
    const controller = new AbortController()

    // Kinukuha at vine-verify ang analysis mula sa backend.
    async function executeAnalysis(): Promise<void> {
      try {
        const response = await fetchTechnicalAnalysis(
          currentPlan.request,
          controller.signal,
        )

        if (controller.signal.aborted) {
          return
        }

        await verifyAnalysisFingerprint(
          response,
          currentPlan.candles,
        )

        if (controller.signal.aborted) {
          return
        }

        setSettled({
          plan: currentPlan,
          attempt,
          state: {
            status: 'success',
            data: response,
          },
        })
      } catch (error) {
        if (controller.signal.aborted) {
          return
        }

        setSettled({
          plan: currentPlan,
          attempt,
          state: {
            status: 'error',
            kind:
              error instanceof AnalysisDataMismatchError
                ? 'mismatch'
                : 'request',
            message: getErrorMessage(error),
          },
        })
      }
    }

    void executeAnalysis()

    // Kinakansela ang lumang request kapag nagbago ang plan.
    return () => {
      controller.abort()
    }
  }, [plan, attempt])

  let state: TechnicalAnalysisState

  // Tinitiyak na ang result ay para sa kasalukuyang request lamang.
  if (plan.status === 'idle') {
    state = { status: 'idle' }
  } else if (plan.status === 'error') {
    state = {
      status: 'error',
      kind: 'mismatch',
      message: plan.message,
    }
  } else if (
    settled?.plan === plan &&
    settled.attempt === attempt
  ) {
    state = settled.state
  } else {
    state = { status: 'loading' }
  }

  // Nagpapasimula ng panibagong analysis request.
  function retry(): void {
    setAttempt((previous) => previous + 1)
  }

  return {
    state,
    retry,
  }
}