
import { useEffect, useMemo, useRef, useState } from 'react'
import { CandlestickChart } from './components/charts/CandlestickChart'
import { ResearchCenter } from './components/research/ResearchCenter'
import { toChartCandles } from './utils/chartCandles'
import type { ChartCandle } from './utils/chartCandles'

import { HistoricalRefreshPanel } from './components/market/HistoricalRefreshPanel'

import { MarketDataStatus } from './components/market/MarketDataStatus'
import { useTechnicalAnalysis } from './hooks/useTechnicalAnalysis'

import {
  IndicatorControls,
} from './components/market/IndicatorControls'

import {
  DEFAULT_INDICATOR_SELECTION,
  buildIndicatorRequests,
} from './utils/indicatorSettings'

import type {
  IndicatorSelection,
  IndicatorSelectionKey,
} from './utils/indicatorSettings'

import {
  buildMovingAverageOverlays,
} from './utils/movingAverageOverlays'
import { buildIndicatorPanes } from './utils/indicatorPanes'
import {
  buildMarketStructureOverlays,
} from './utils/marketStructureOverlays'

import {
  MarketStructureStatus,
} from './components/market/MarketStructureStatus'

import {
  fetchMarketCandles,
  fetchMarketDataSeries,
  MarketDataApiError,
} from './services/marketDataApi'
import type {
  CandlePageResponse,
  SeriesMetadata,
  Timeframe,
} from './types/marketData'
import './App.css'

type Workspace = 'Markets' | 'Research' | 'Backtesting' | 'Models'

type LoadState<T> =
  | { status: 'idle' }
  | { status: 'loading' }
  | { status: 'success'; data: T }
  | { status: 'error'; message: string }

const TIMEFRAMES: Timeframe[] = [
  'M1', 'M5', 'M15', 'H1', 'H4', 'D1',
]

const WORKSPACES: Workspace[] = [
  'Markets', 'Research', 'Backtesting', 'Models',
]

// Convert unexpected errors into a safe message for the interface.
function getErrorMessage(error: unknown): string {
  if (error instanceof MarketDataApiError) {
    return error.message
  }

  return 'An unexpected market-data error occurred.'
}

// Select XAU/USD when available, otherwise use the first registered series.
function selectInitialSeries(
  series: SeriesMetadata[],
): number | null {
  if (series.length === 0) return null

  const preferred = series.find(
    (item) => item.instrument === 'XAU/USD',
  )

  return (preferred ?? series[0]).id
}

// Format a stored UTC timestamp for the research terminal.
function formatUtcTimestamp(value: string | null): string {
  if (!value) return 'Not available'

  const date = new Date(value)

  if (Number.isNaN(date.getTime())) {
    return 'Invalid timestamp'
  }

  return new Intl.DateTimeFormat('en-GB', {
    timeZone: 'UTC',
    year: 'numeric',
    month: 'short',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(date) + ' UTC'
}

// Derive useful display decimals without exposing fixed-width DB padding.
function getPricePrecision(prices: string[]): number {
  let precision = 2
  for (const price of prices) {
    const fraction = price.split('.')[1]?.replace(/0+$/, '') ?? ''
    precision = Math.max(precision, fraction.length)
  }
  return Math.min(8, precision)
}

// Render the trading terminal and coordinate read-only market-data requests.
function App() {
  const [workspace, setWorkspace] = useState<Workspace>('Markets')
  const [timeframe, setTimeframe] = useState<Timeframe>('H1')
  const [selectedSeriesId, setSelectedSeriesId] = useState<number | null>(null)

  // Naglalaman ng kasalukuyang indicator selection ng user.
  const [indicatorSelection, setIndicatorSelection] =
    useState<IndicatorSelection>(
      () => ({ ...DEFAULT_INDICATOR_SELECTION }),
    )

  const [seriesState, setSeriesState] =
    useState<LoadState<SeriesMetadata[]>>({ status: 'idle' })

  const [candleState, setCandleState] =
    useState<LoadState<CandlePageResponse>>({ status: 'idle' })

  const [seriesReload, setSeriesReload] = useState(0)
  const [candleReload, setCandleReload] = useState(0)
  const [loadingOlder, setLoadingOlder] = useState(false)
  const [olderError, setOlderError] = useState<string | null>(null)
  const olderRequestRef = useRef<AbortController | null>(null)
  const olderInFlightRef = useRef(false)

  // Discover registered financial series when the dashboard starts.
  useEffect(() => {
    const controller = new AbortController()

    async function loadSeries() {
      setSeriesState({ status: 'loading' })

      try {
        const series = await fetchMarketDataSeries(controller.signal)

        if (controller.signal.aborted) return

        setSeriesState({ status: 'success', data: series })

        setSelectedSeriesId((current) => {
          if (current !== null && series.some((item) => item.id === current)) {
            return current
          }
          return selectInitialSeries(series)
        })
      } catch (error) {
        if (controller.signal.aborted) return

        setSeriesState({
          status: 'error',
          message: getErrorMessage(error),
        })
        setSelectedSeriesId(null)
        setCandleState({ status: 'idle' })
      }
    }

    void loadSeries()

    // Abort obsolete requests during unmount or development remount.
    return () => controller.abort()
  }, [seriesReload])

  // Cancel pagination when the financial series or timeframe changes.
  useEffect(() => {
    return () => {
      olderRequestRef.current?.abort()
      olderRequestRef.current = null
      olderInFlightRef.current = false
    }
  }, [selectedSeriesId, timeframe, candleReload])

  // Fetch candles whenever the selected financial identity or timeframe changes.
  useEffect(() => {
    if (selectedSeriesId === null || seriesState.status !== 'success') {
      return
    }

    const controller = new AbortController()

    async function loadCandles() {
      setOlderError(null)
      setLoadingOlder(false)
      setCandleState({ status: 'loading' })

      try {
        const page = await fetchMarketCandles(
          {
            seriesId: selectedSeriesId as number,
            timeframe,
            limit: 200,
          },
          controller.signal,
        )

        if (controller.signal.aborted) return

        setCandleState({ status: 'success', data: page })
      } catch (error) {
        if (controller.signal.aborted) return

        setCandleState({
          status: 'error',
          message: getErrorMessage(error),
        })
      }
    }

    void loadCandles()

    // Do not let an older timeframe or series request overwrite new data.
    return () => controller.abort()
  }, [selectedSeriesId, timeframe, candleReload, seriesState.status])

  // Change the financial series and clear data from the previous identity.
  function changeSeries(value: string) {
    const nextId = Number(value)

    if (!Number.isSafeInteger(nextId)) return

    olderRequestRef.current?.abort()
    olderInFlightRef.current = false
    setLoadingOlder(false)
    setOlderError(null)
    setCandleState({ status: 'idle' })
    setSelectedSeriesId(nextId)
  }

  // Change timeframe without displaying candles from the previous one.
  function changeTimeframe(value: Timeframe) {
    olderRequestRef.current?.abort()
    olderInFlightRef.current = false
    setLoadingOlder(false)
    setOlderError(null)
    setCandleState({ status: 'idle' })
    setTimeframe(value)
  }

  // Retry the failed discovery or candle request without reloading the browser.
  function retrySeries() {
    setSeriesReload((value) => value + 1)
  }

  function retryCandles() {
    olderRequestRef.current?.abort()
    olderInFlightRef.current = false
    setLoadingOlder(false)
    setOlderError(null)
    setCandleState({ status: 'idle' })
    setCandleReload((value) => value + 1)
  }

  const availableSeries =
    seriesState.status === 'success' ? seriesState.data : []

  const selectedSeries = availableSeries.find(
    (series) => series.id === selectedSeriesId,
  )

  
  const loadedPage =
    candleState.status === 'success' ? candleState.data : null

  // Never render a previous series or timeframe after selection changes.
  const activePage =
    loadedPage &&
    loadedPage.series.id === selectedSeriesId &&
    loadedPage.timeframe === timeframe
      ? loadedPage
      : null

  const latestStoredTime =
    activePage?.metadata.latest_available_open_time ?? null

  // Use only significant observed decimals for chart labels (2–8 digits).
  const pricePrecision = useMemo(() => {
    if (!activePage) return 2
    return getPricePrecision(
      activePage.candles.flatMap((row) => [
        row.open, row.high, row.low, row.close,
      ]),
    )
  }, [activePage])

  // Request an exclusive older page and prepend it without replacing newer data.
  async function loadOlderCandles() {
    if (
      !activePage ||
      !activePage.pagination.has_more ||
      !activePage.pagination.next_before ||
      olderInFlightRef.current
    ) return

    const seriesId = activePage.series.id
    const requestedTimeframe = activePage.timeframe
    const before = activePage.pagination.next_before
    const earliest = activePage.candles[0]?.open_time
    if (!earliest) return

    const controller = new AbortController()
    olderRequestRef.current = controller
    olderInFlightRef.current = true
    setLoadingOlder(true)
    setOlderError(null)

    try {
      const olderPage = await fetchMarketCandles(
        { seriesId, timeframe: requestedTimeframe, limit: 200, before },
        controller.signal,
      )
      if (controller.signal.aborted) return

      // An exclusive cursor must return strictly older, nonoverlapping rows.
      const rows = olderPage.candles
      if (
        olderPage.series.id !== seriesId ||
        olderPage.timeframe !== requestedTimeframe ||
        rows.length === 0 ||
        rows.some((row) => Date.parse(row.open_time) >= Date.parse(earliest)) ||
        (olderPage.pagination.has_more && olderPage.pagination.next_before === before)
      ) {
        throw new Error('Historical pagination returned an inconsistent page.')
      }

      setCandleState((current) => {
        if (
          current.status !== 'success' ||
          current.data.series.id !== seriesId ||
          current.data.timeframe !== requestedTimeframe ||
          current.data.pagination.next_before !== before
        ) return current

        return {
          status: 'success',
          data: {
            ...current.data,
            candles: [...rows, ...current.data.candles],
            pagination: olderPage.pagination,
          },
        }
      })
    } catch (error) {
      if (!controller.signal.aborted) {
        setOlderError(error instanceof Error ? error.message : getErrorMessage(error))
      }
    } finally {
      if (olderRequestRef.current === controller) {
        olderRequestRef.current = null
        olderInFlightRef.current = false
        setLoadingOlder(false)
      }
    }
  }

  // Chart conversion is display-only; preserve API Decimal strings in state.
  const chartResult = useMemo(() => {
    const empty: ChartCandle[] = []

    if (!activePage || activePage.candles.length === 0) {
      return { data: empty, error: null as string | null }
    }

    try {
      return {
        data: toChartCandles(activePage.candles),
        error: null as string | null,
      }
    } catch {
      // Fail visibly instead of displaying misleading financial prices.
      return {
        data: empty,
        error: 'Stored historical candles could not be displayed safely.',
      }
    }
  }, [activePage])

  // Binubuo ang indicator requests mula sa kasalukuyang selection.
  const selectedIndicators = useMemo(
    () => buildIndicatorRequests(indicatorSelection),
    [indicatorSelection],
  )

  // Tinutukoy kung may analysis feature na enabled.
  const hasSelectedAnalysis =
    selectedIndicators.length > 0 ||
    indicatorSelection.marketStructure

  // Kumukuha ng verified analysis ayon sa pinili ng user.
  const {
    state: analysisState,
    retry: retryAnalysis,
  } = useTechnicalAnalysis({
    page:
      workspace === 'Markets' && !chartResult.error
        ? activePage
        : null,
    indicators: selectedIndicators,
    marketStructure: indicatorSelection.marketStructure,
  })

  // Kinukuha lamang ang analysis na pumasa sa verification.
  const verifiedAnalysis =
    analysisState.status === 'success'
      ? analysisState.data
      : null

  // Kino-convert ang analysis sa display-ready chart overlays.
  const movingAverageResult = useMemo(() => {
    if (!verifiedAnalysis) {
      return {
        overlays: [],
        error: null,
      }
    }

    try {
      return {
        overlays: buildMovingAverageOverlays(
          verifiedAnalysis,
          chartResult.data,
        ),
        error: null,
      }
    } catch (error) {
      return {
        overlays: [],
        error:
          error instanceof Error
            ? error.message
            : 'Moving average overlays could not be displayed.',
      }
    }
  }, [verifiedAnalysis, chartResult.data])

  // Inihahanda ang native indicator panes mula sa verified analysis lamang.
  const indicatorPaneResult = useMemo(() => {
    if (!verifiedAnalysis) {
      return { panes: [], error: null }
    }

    try {
      return {
        panes: buildIndicatorPanes(verifiedAnalysis, chartResult.data),
        error: null,
      }
    } catch (error) {
      return {
        panes: [],
        error:
          error instanceof Error
            ? error.message
            : 'Indicator panes could not be displayed.',
      }
    }
  }, [verifiedAnalysis, chartResult.data])

  // Kino-convert ang verified market structure sa chart overlays.
  const marketStructureResult = useMemo(() => {
    if (!verifiedAnalysis) {
      return {
        overlays: {
          markers: [],
          levels: [],
        },
        error: null,
      }
    }

    try {
      return {
        overlays: buildMarketStructureOverlays(
          verifiedAnalysis,
          chartResult.data,
        ),
        error: null,
      }
    } catch (error) {
      return {
        overlays: {
          markers: [],
          levels: [],
        },
        error:
          error instanceof Error
            ? error.message
            : 'Market structure could not be displayed.',
      }
    }
  }, [verifiedAnalysis, chartResult.data])

  // Ina-update ang indicator na pinili ng user.
  function changeIndicatorSelection(
    key: IndicatorSelectionKey,
    enabled: boolean,
  ): void {
    setIndicatorSelection((current) => {
      if (current[key] === enabled) {
        return current
      }

      return {
        ...current,
        [key]: enabled,
      }
    })
  }

  // Ibinabalik ang indicator selection sa approved defaults.
  function resetIndicatorSelection(): void {
    setIndicatorSelection({
      ...DEFAULT_INDICATOR_SELECTION,
    })
  }

  return (
    <div className="terminal">
      <header className="terminal-header">
        <div className="brand">
          <div className="brand-mark" aria-hidden="true">M</div>
          <div>
            <strong>MarketLens <span>AI</span></strong>
            <p>Trading Research Terminal</p>
          </div>
        </div>

        <div className="header-right">
          <span className="environment-tag">LOCAL WORKSPACE</span>
          <span className="header-divider" aria-hidden="true" />
          <span className="session-label">Research Mode</span>
        </div>
      </header>

      <div className="terminal-body">
        <nav className="navigation" aria-label="Main navigation">
          <p className="navigation-heading">WORKSPACE</p>

          {WORKSPACES.map((item) => (
            <button
              key={item}
              type="button"
              className={`nav-button ${workspace === item ? 'active' : ''}`}
              aria-current={workspace === item ? 'page' : undefined}
              onClick={() => setWorkspace(item)}
            >
              <span className="nav-symbol" aria-hidden="true">
                {item === 'Markets' ? '◈' :
                  item === 'Research' ? '◎' :
                    item === 'Backtesting' ? '▤' : '◇'}
              </span>
              {item}
            </button>
          ))}

          <div className="navigation-footer">
            <span className="muted-label">APPLICATION</span>
            <span>Local research environment</span>
          </div>
        </nav>

        <main className="main-content">
          {workspace === 'Markets' ? (
            <>
              <section className="market-toolbar" aria-label="Market controls">
                <div className="instrument-details">
                  <span className="instrument-icon" aria-hidden="true">
                    Au
                  </span>

                  <div>
                    <h1>
                      {selectedSeries?.instrument ?? 'Market Data'}
                      <span>
                        {selectedSeries
                          ? `${selectedSeries.source} / ${selectedSeries.quote_type.toUpperCase()}`
                          : 'Select a registered series'}
                      </span>
                    </h1>

                    <p>
                      Historical research ·{' '}
                      {selectedSeries
                        ? `Feed: ${selectedSeries.feed} · ${selectedSeries.price_unit}`
                        : 'No series selected'}
                    </p>
                  </div>
                </div>

                <div className="toolbar-actions">
                  <label className="series-selector-label" htmlFor="series-select">
                    FINANCIAL SERIES
                  </label>

                  <select
                    id="series-select"
                    className="series-select"
                    aria-label="Financial series"
                    value={selectedSeriesId ?? ''}
                    onChange={(event) => changeSeries(event.target.value)}
                    disabled={
                      seriesState.status !== 'success' ||
                      availableSeries.length === 0
                    }
                  >
                    {availableSeries.length === 0 && (
                      <option value="">No series available</option>
                    )}

                    {availableSeries.map((series) => (
                      <option key={series.id} value={series.id}>
                        {series.instrument} · {series.source} ·{' '}
                        {series.quote_type.toUpperCase()} · {series.feed}
                      </option>
                    ))}
                  </select>

                  <div
                    className="timeframe-picker"
                    role="group"
                    aria-label="Chart timeframe"
                  >
                    {TIMEFRAMES.map((value) => (
                      <button
                        key={value}
                        type="button"
                        className={timeframe === value ? 'selected' : ''}
                        aria-pressed={timeframe === value}
                        onClick={() => changeTimeframe(value)}
                      >
                        {value}
                      </button>
                    ))}
                  </div>
                </div>
              </section>



              {selectedSeriesId !== null && selectedSeries && (
                <HistoricalRefreshPanel
                  key={`${selectedSeriesId}-${timeframe}`}
                  seriesId={selectedSeriesId}
                  timeframe={timeframe}
                  onCompleted={retryCandles}
                />
              )}


              <div className="workspace-grid">
                <section className="chart-panel" aria-label="Market chart">
                  <div className="panel-heading">
                    <div>
                      <span className="eyebrow">MARKET WORKSPACE</span>
                      <h2>
                        {selectedSeries?.instrument ?? 'Historical Market Data'}
                        <span> · {timeframe}</span>
                      </h2>
                    </div>
                    
                    {/* Chart controls: refreshes stored candles without downloading new data. */}
                    <div className="chart-heading-actions">
                      <span className="neutral-status">Historical data</span>

                      <button
                        type="button"
                        className="chart-refresh-button"
                        onClick={retryCandles}
                        disabled={
                          selectedSeriesId === null ||
                          seriesState.status !== 'success' ||
                          candleState.status === 'loading'
                        }
                        aria-label="Refresh stored market candles"
                      >
                        {candleState.status === 'loading'
                          ? 'Loading…'
                          : 'Refresh Chart'}
                      </button>
                    </div>

                  </div>

                  {/* Ipinapakita ang metadata para sa napiling series at timeframe. */}
                 {/* Ginagamit ang source identity para sa tamang market-session rules. */}
                <MarketDataStatus
                  timeframe={timeframe}
                  source={selectedSeries?.source ?? null}
                  metadata={activePage?.metadata ?? null}
                />

                  {selectedSeries && activePage &&
                  activePage.candles.length > 0 &&
                  !chartResult.error ? (
                    <div className="chart-view">
                      <div className="chart-information">
                        <span>
                          {activePage.candles.length} complete candles
                        </span>
                        <span>
                          Latest stored: {formatUtcTimestamp(latestStoredTime)}
                        </span>
                      </div>
                      <div
                        className="chart-canvas"
                        style={
                          indicatorPaneResult.panes.length > 0
                            ? { minHeight: 420 + indicatorPaneResult.panes.length * 160 }
                            : undefined
                        }
                      >
                      <CandlestickChart
                        key={`${activePage.series.id}-${activePage.timeframe}`}
                        candles={chartResult.data}
                        movingAverageOverlays={movingAverageResult.overlays}
                        indicatorPanes={indicatorPaneResult.panes}
                        marketStructureOverlays={marketStructureResult.overlays}
                        hasMore={activePage.pagination.has_more}
                        loadingOlder={loadingOlder}
                        autoLoadEnabled={!olderError}
                        pricePrecision={pricePrecision}
                        onLoadOlder={() => {
                          void loadOlderCandles()
                        }}
                      />
                    </div>
                      <div className="history-status" aria-live="polite">
                        {loadingOlder && <span>Loading older candles…</span>}
                        {olderError && (
                          <span role="alert">
                            {olderError}{' '}
                            <button type="button" onClick={() => { void loadOlderCandles() }}>
                              Retry older history
                            </button>
                          </span>
                        )}
                        {!loadingOlder && !olderError && !activePage.pagination.has_more && (
                          <span>Beginning of available stored history</span>
                        )}
                      </div>
                    </div>
                  ) : (
                    <div className="chart-placeholder">
                      <div className="placeholder-content" aria-live="polite">
                        {seriesState.status === 'loading' && (
                          <>
                            <h3>Discovering financial series</h3>
                            <p>Checking registered instruments and providers.</p>
                          </>
                        )}

                        {seriesState.status === 'error' && (
                          <>
                            <h3>Series discovery failed</h3>
                            <p role="alert">{seriesState.message}</p>
                            <button
                              className="retry-button"
                              onClick={retrySeries}
                              type="button"
                            >
                              Retry connection
                            </button>
                          </>
                        )}

                        {seriesState.status === 'success' &&
                          availableSeries.length === 0 && (
                            <>
                              <h3>No registered financial series</h3>
                              <p>
                                Register an active financial identity through
                                the existing backend workflow.
                              </p>
                              <button
                                className="retry-button"
                                type="button"
                                onClick={retrySeries}
                              >
                                Refresh series
                              </button>
                            </>
                          )}

                        {selectedSeries && candleState.status === 'loading' && (
                          <>
                            <h3>Loading historical candles</h3>
                            <p>
                              Retrieving complete {timeframe} candles from
                              PostgreSQL.
                            </p>
                          </>
                        )}

                        {selectedSeries && candleState.status === 'error' && (
                          <>
                            <h3>Candle request failed</h3>
                            <p role="alert">{candleState.message}</p>
                            <button
                              className="retry-button"
                              type="button"
                              onClick={retryCandles}
                            >
                              Retry candle request
                            </button>
                          </>
                        )}

                        {selectedSeries && chartResult.error && (
                          <>
                            <h3>Historical data validation failed</h3>
                            <p role="alert">{chartResult.error}</p>
                            <button
                              className="retry-button"
                              type="button"
                              onClick={retryCandles}
                            >
                              Reload historical data
                            </button>
                          </>
                        )}

                       {selectedSeries && activePage &&
                        activePage.candles.length === 0 && (
                          <>
                            <h3>No historical candles available</h3>

                            <p>
                              No complete {timeframe} candles are stored for
                              the selected financial series.
                            </p>

                            <p>
                              Use Update Historical Data above the chart
                              to download candles for this timeframe.
                            </p>

                            {/* Reload PostgreSQL candles after a download finishes. */}
                            <button
                              className="retry-button"
                              type="button"
                              onClick={retryCandles}
                            >
                              Check for New Candles
                            </button>
                          </>
                        )}

                        {seriesState.status === 'idle' && (
                          <p>Preparing market-data connection.</p>
                        )}
                      </div>
                    </div>
                  )}

                  <div className="panel-footer">
                    <span>
                      Coverage: {activePage
                        ? activePage.metadata.coverage_status
                        : 'Not checked'}
                    </span>
                    <span>
                      {activePage
                        ? `${activePage.candles.length} loaded · More history: ${
                          activePage.pagination.has_more ? 'Yes' : 'No'
                        }`
                        : 'Timezone: UTC'}
                    </span>
                  </div>
                </section>

                <aside className="research-panel" aria-label="Research tools">
                  <div className="panel-heading">
                    <div>
                      <span className="eyebrow">RESEARCH CENTER</span>
                      <h2>Market Intelligence</h2>
                    </div>
                  </div>

                  <div className="research-section">
                    <span className="section-index">01 / TECHNICAL ANALYSIS</span>

                    <IndicatorControls
                      selection={indicatorSelection}
                      analysisState={analysisState}
                      onChange={changeIndicatorSelection}
                      onReset={resetIndicatorSelection}
                    />

                    {!hasSelectedAnalysis && (
                      <p role="status">
                        No indicators selected.
                        Historical candles remain visible.
                      </p>
                    )}

                    {hasSelectedAnalysis &&
                      analysisState.status === 'idle' && (
                        <p role="status">Waiting for historical candles.</p>
                      )}

                    {analysisState.status === 'loading' && (
                      <p role="status">
                        Calculating and verifying technical analysis...
                      </p>
                    )}

                    {analysisState.status === 'success' && (
                      <div className="technical-analysis-summary">
                        <p role="status">Technical analysis verified.</p>

                        <p>
                          Analyzed candles:{' '}
                          {analysisState.data.provenance.output_candle_count}
                        </p>

                        <p>
                          Overall availability:{' '}
                          {analysisState.data.data_quality.availability.replace(
                            /_/g,
                            ' ',
                          )}
                        </p>

                        <p>
                          Analysis cutoff:{' '}
                          {formatUtcTimestamp(
                            analysisState.data.analysis_range.as_of,
                          )}
                        </p>

                        <p>Dataset fingerprint matched.</p>

                        {analysisState.data.data_quality.warnings.length > 0 && (
                          <details className="analysis-quality-warnings">
                            <summary>
                              Data quality warnings (
                              {analysisState.data.data_quality.warnings.length})
                            </summary>

                            <ul>
                              {analysisState.data.data_quality.warnings.map(
                                (warning, index) => (
                                  <li key={`${warning.code}-${index}`}>
                                    <strong>
                                      {warning.code.replace(/_/g, ' ')}
                                    </strong>

                                    <p>{warning.message}</p>
                                  </li>
                                ),
                              )}
                            </ul>
                          </details>
                        )}
                      </div>
                    )}

                    {analysisState.status === 'error' && (
                      <>
                        <p role="alert">{analysisState.message}</p>

                        <button
                          type="button"
                          className="retry-button"
                          onClick={
                            analysisState.kind === 'mismatch'
                              ? retryCandles
                              : retryAnalysis
                          }
                        >
                          {analysisState.kind === 'mismatch'
                            ? 'Refresh Chart'
                            : 'Retry Analysis'}
                        </button>
                      </>
                    )}

                    {movingAverageResult.error && (
                      <p role="alert">{movingAverageResult.error}</p>
                    )}

                    {indicatorPaneResult.error && (
                      <p role="alert">{indicatorPaneResult.error}</p>
                    )}

                    {marketStructureResult.error && (
                      <p role="alert">{marketStructureResult.error}</p>
                    )}

                    {indicatorSelection.marketStructure &&
                      verifiedAnalysis?.market_structure && (
                        <MarketStructureStatus
                          structure={verifiedAnalysis.market_structure}
                        />
                      )}
                  </div>

                  <div className="research-section">
                    <span className="section-index">02 / FUNDAMENTALS</span>
                    <h3>Economic Events</h3>
                    <p>Explore stored economic releases, observations and official news.</p>
                    <button type="button" className="retry-button" onClick={() => setWorkspace('Research')}>
                      Open Research Center
                    </button>
                  </div>

                  <div className="research-section">
                    <span className="section-index">03 / AI RESEARCH</span>
                    <h3>Research Reports</h3>
                    <p>
                      Evidence-backed AI research will appear in a later phase.
                    </p>
                    <span className="pending-label">Planned</span>
                  </div>
                </aside>
              </div>
            </>
          ) : workspace === 'Research' ? (
            <ResearchCenter />
          ) : (
            <section className="future-workspace">
              <span className="eyebrow">MARKETLENS WORKSPACE</span>
              <h1>{workspace}</h1>
              <p>
                This workspace is reserved for a future development phase.
                No research results or trading signals are available yet.
              </p>
              <button type="button" onClick={() => setWorkspace('Markets')}>
                Return to Markets
              </button>
            </section>
          )}
        </main>
      </div>

      <footer className="terminal-statusbar">
        <span>MARKETLENS AI</span>
        <span>Historical research only · No live execution</span>
        <span>UTC</span>
      </footer>
    </div>
  )
}

export default App
