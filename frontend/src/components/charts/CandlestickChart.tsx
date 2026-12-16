import { useEffect, useRef } from 'react'
import { CandlestickSeries, ColorType, createChart } from 'lightweight-charts'
import type { CandlestickData, IChartApi, ISeriesApi, UTCTimestamp } from 'lightweight-charts'

/** One display-ready UTC candlestick with numeric OHLC coordinates. */
export type ChartCandle = CandlestickData<UTCTimestamp>

interface CandlestickChartProps {
  candles: ChartCandle[]
  hasMore?: boolean
  loadingOlder?: boolean
  autoLoadEnabled?: boolean
  pricePrecision?: number
  onLoadOlder?: () => void
}

/** Render historical candles, page older history, and maintain chart navigation. */
export function CandlestickChart({
  candles,
  hasMore = false,
  loadingOlder = false,
  autoLoadEnabled = true,
  pricePrecision = 2,
  onLoadOlder,
}: CandlestickChartProps) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const chartRef = useRef<IChartApi | null>(null)
  const seriesRef = useRef<ISeriesApi<'Candlestick'> | null>(null)
  const previousCandlesRef = useRef<ChartCandle[]>([])
  const onLoadOlderRef = useRef(onLoadOlder)
  const hasMoreRef = useRef(hasMore)
  const loadingOlderRef = useRef(loadingOlder)
  const autoLoadEnabledRef = useRef(autoLoadEnabled)
  const requestPendingRef = useRef(false)

  // Refresh scroll-handler inputs after React renders, not during render.
  useEffect(() => {
    onLoadOlderRef.current = onLoadOlder
    hasMoreRef.current = hasMore
    loadingOlderRef.current = loadingOlder
    autoLoadEnabledRef.current = autoLoadEnabled
    if (!loadingOlder && !hasMore) requestPendingRef.current = false
  }, [onLoadOlder, hasMore, loadingOlder, autoLoadEnabled])

  // Create one chart instance and release its listeners/resources on cleanup.
  useEffect(() => {
    const container = containerRef.current
    if (!container) return

    const chart = createChart(container, {
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid, color: '#111925' },
        textColor: '#9caabb',
        attributionLogo: true,
      },
      grid: {
        vertLines: { color: '#202c3b' },
        horzLines: { color: '#202c3b' },
      },
      rightPriceScale: { borderColor: '#354255' },
      timeScale: {
        borderColor: '#354255',
        timeVisible: true,
        secondsVisible: false,
        rightOffset: 8,
      },
      crosshair: {
        vertLine: { color: '#587080', labelBackgroundColor: '#354c5b' },
        horzLine: { color: '#587080', labelBackgroundColor: '#354c5b' },
      },
      handleScroll: true,
      handleScale: true,
    })

    // Initialize with a safe price formatter; updated by a later effect.
    const series = chart.addSeries(CandlestickSeries, {
      upColor: '#36b8a6',
      downColor: '#e06b75',
      borderUpColor: '#36b8a6',
      borderDownColor: '#e06b75',
      wickUpColor: '#36b8a6',
      wickDownColor: '#e06b75',
      priceFormat: { type: 'price', precision: 2, minMove: 0.01 },
    })

    chartRef.current = chart
    seriesRef.current = series

    // Ask for earlier candles only near the left edge, avoiding duplicate calls.
    const onRangeChange = () => {
      if (
        !autoLoadEnabledRef.current ||
        !hasMoreRef.current ||
        loadingOlderRef.current ||
        requestPendingRef.current ||
        previousCandlesRef.current.length === 0
      ) return

      const range = chart.timeScale().getVisibleLogicalRange()
      if (!range) return
      const bars = series.barsInLogicalRange(range)
      if (bars && bars.barsBefore < 35) {
        requestPendingRef.current = true
        onLoadOlderRef.current?.()
      }
    }

    chart.timeScale().subscribeVisibleLogicalRangeChange(onRangeChange)

    return () => {
      chart.timeScale().unsubscribeVisibleLogicalRangeChange(onRangeChange)
      chartRef.current = null
      seriesRef.current = null
      previousCandlesRef.current = []
      requestPendingRef.current = false
      chart.remove()
    }
  }, [])

  // Keep price-axis precision appropriate to stored candle price granularity.
  useEffect(() => {
    if (!Number.isInteger(pricePrecision) || pricePrecision < 2 || pricePrecision > 8) return
    seriesRef.current?.applyOptions({
      priceFormat: {
        type: 'price',
        precision: pricePrecision,
        minMove: 10 ** -pricePrecision,
      },
    })
  }, [pricePrecision])

  // Prepend historical bars without jumping away from the visible price range.
  useEffect(() => {
    const chart = chartRef.current
    const series = seriesRef.current
    if (!chart || !series) return

    const previous = previousCandlesRef.current
    const priorRange = chart.timeScale().getVisibleLogicalRange()
    const newPrefixCount = candles.length - previous.length
    const prepended =
      previous.length > 0 &&
      newPrefixCount > 0 &&
      candles[newPrefixCount]?.time === previous[0]?.time &&
      candles[candles.length - 1]?.time === previous[previous.length - 1]?.time

    series.setData(candles)
    previousCandlesRef.current = candles
    requestPendingRef.current = false

    if (prepended && priorRange) {
      chart.timeScale().setVisibleLogicalRange({
        from: priorRange.from + newPrefixCount,
        to: priorRange.to + newPrefixCount,
      })
    } else if (previous.length === 0 && candles.length > 0) {
      chart.timeScale().setVisibleLogicalRange({
        from: Math.max(0, candles.length - 90),
        to: candles.length + 5,
      })
    }
  }, [candles])

  // Return the viewport to the latest locally stored historical candles.
  function showLatestCandles() {
    chartRef.current?.timeScale().scrollToRealTime()
  }

  return (
    <div className="chart-shell">
      <div
        ref={containerRef}
        className="candlestick-chart"
        role="img"
        aria-label="Historical OHLC candlestick chart"
      />
      <button
        className="chart-latest-button"
        type="button"
        onClick={showLatestCandles}
        aria-label="Scroll to latest stored candles"
      >
        Latest candles
      </button>
    </div>
  )
}
