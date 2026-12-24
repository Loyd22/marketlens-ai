import { useLayoutEffect, useRef } from 'react'

import {
  CandlestickSeries,
  ColorType,
  HistogramSeries,
  LineSeries,
  LineStyle,
  createChart,
  createSeriesMarkers,
} from 'lightweight-charts'

import type {
  MarketStructureOverlays,
} from '../../utils/marketStructureOverlays'

import type {
  AutoscaleInfo,
  CandlestickData,
  IChartApi,
  IPaneApi,
  ISeriesApi,
  Time,
  UTCTimestamp,
} from 'lightweight-charts'

import type {
  MovingAverageOverlay,
} from '../../utils/movingAverageOverlays'
import type { IndicatorPane } from '../../utils/indicatorPanes'

// Isang display-ready historical candlestick.
export type ChartCandle =
  CandlestickData<UTCTimestamp>

interface CandlestickChartProps {
  candles: ChartCandle[]
  movingAverageOverlays?: MovingAverageOverlay[]
  indicatorPanes?: IndicatorPane[]
  hasMore?: boolean
  loadingOlder?: boolean
  autoLoadEnabled?: boolean
  pricePrecision?: number
  onLoadOlder?: () => void
  marketStructureOverlays?: MarketStructureOverlays
}

const EMPTY_OVERLAYS: MovingAverageOverlay[] = []
const EMPTY_PANES: IndicatorPane[] = []
const EMPTY_MARKET_STRUCTURE: MarketStructureOverlays = {
  markers: [],
  levels: [],
}

// Namamahala sa candlestick chart, overlays, at chart navigation.
export function CandlestickChart({
  candles,
  movingAverageOverlays = EMPTY_OVERLAYS,
  indicatorPanes = EMPTY_PANES,
  marketStructureOverlays = EMPTY_MARKET_STRUCTURE,
  hasMore = false,
  loadingOlder = false,
  autoLoadEnabled = true,
  pricePrecision = 2,
  onLoadOlder,
}: CandlestickChartProps) {
  const containerRef =
    useRef<HTMLDivElement | null>(null)

  const chartRef =
    useRef<IChartApi | null>(null)

  const seriesRef =
    useRef<ISeriesApi<'Candlestick'> | null>(null)

  const previousCandlesRef =
    useRef<ChartCandle[]>([])

  const onLoadOlderRef = useRef(onLoadOlder)
  const hasMoreRef = useRef(hasMore)
  const loadingOlderRef = useRef(loadingOlder)
  const autoLoadEnabledRef = useRef(autoLoadEnabled)
  const requestPendingRef = useRef(false)

  // Ina-update ang inputs na ginagamit sa chart scrolling.
  useLayoutEffect(() => {
    onLoadOlderRef.current = onLoadOlder
    hasMoreRef.current = hasMore
    loadingOlderRef.current = loadingOlder
    autoLoadEnabledRef.current = autoLoadEnabled

    if (!loadingOlder && !hasMore) {
      requestPendingRef.current = false
    }
  }, [
    onLoadOlder,
    hasMore,
    loadingOlder,
    autoLoadEnabled,
  ])

  // Gumagawa ng isang chart instance at naglilinis ng resources.
  useLayoutEffect(() => {
    const container = containerRef.current

    if (!container) return

    const chart = createChart(container, {
      autoSize: true,

      layout: {
        background: {
          type: ColorType.Solid,
          color: '#111925',
        },
        textColor: '#9caabb',
        attributionLogo: true,
        panes: {
          separatorColor: '#354255',
          separatorHoverColor: '#587080',
        },
      },

      grid: {
        vertLines: {
          color: '#202c3b',
        },

        horzLines: {
          color: '#202c3b',
        },
      },

      rightPriceScale: {
        borderColor: '#354255',
      },

      timeScale: {
        borderColor: '#354255',
        timeVisible: true,
        secondsVisible: false,
        rightOffset: 8,
      },

      crosshair: {
        vertLine: {
          color: '#587080',
          labelBackgroundColor: '#354c5b',
        },

        horzLine: {
          color: '#587080',
          labelBackgroundColor: '#354c5b',
        },
      },

      handleScroll: true,
      handleScale: true,
    })

    // Gumagawa ng pangunahing candlestick series.
    const series = chart.addSeries(
      CandlestickSeries,
      {
        upColor: '#36b8a6',
        downColor: '#e06b75',
        borderUpColor: '#36b8a6',
        borderDownColor: '#e06b75',
        wickUpColor: '#36b8a6',
        wickDownColor: '#e06b75',

        priceFormat: {
          type: 'price',
          precision: 2,
          minMove: 0.01,
        },
      },
    )

    chartRef.current = chart
    seriesRef.current = series

    // Humihingi ng older candles kapag papalapit sa kaliwang dulo.
    const onRangeChange = () => {
      if (
        !autoLoadEnabledRef.current ||
        !hasMoreRef.current ||
        loadingOlderRef.current ||
        requestPendingRef.current ||
        previousCandlesRef.current.length === 0
      ) {
        return
      }

      const range =
        chart.timeScale().getVisibleLogicalRange()

      if (!range) return

      const bars = series.barsInLogicalRange(range)

      if (bars && bars.barsBefore < 35) {
        requestPendingRef.current = true
        onLoadOlderRef.current?.()
      }
    }

    chart
      .timeScale()
      .subscribeVisibleLogicalRangeChange(
        onRangeChange,
      )

    // Tinatanggal ang chart at listeners kapag hindi na ginagamit.
    return () => {
      chart
        .timeScale()
        .unsubscribeVisibleLogicalRangeChange(
          onRangeChange,
        )

      chartRef.current = null
      seriesRef.current = null
      previousCandlesRef.current = []
      requestPendingRef.current = false

      chart.remove()
    }
  }, [])

  // Ina-update ang decimal precision ng chart prices.
  useLayoutEffect(() => {
    if (
      !Number.isInteger(pricePrecision) ||
      pricePrecision < 2 ||
      pricePrecision > 8
    ) {
      return
    }

    seriesRef.current?.applyOptions({
      priceFormat: {
        type: 'price',
        precision: pricePrecision,
        minMove: 10 ** -pricePrecision,
      },
    })
  }, [pricePrecision])

  // Ina-update ang candles habang pinapanatili ang chart viewport.
  useLayoutEffect(() => {
    const chart = chartRef.current
    const series = seriesRef.current

    if (!chart || !series) return

    const previous = previousCandlesRef.current

    const priorRange =
      chart.timeScale().getVisibleLogicalRange()

    const newPrefixCount =
      candles.length - previous.length

    const prepended =
      previous.length > 0 &&
      newPrefixCount > 0 &&
      candles[newPrefixCount]?.time ===
        previous[0]?.time &&
      candles[candles.length - 1]?.time ===
        previous[previous.length - 1]?.time

    series.setData(candles)

    previousCandlesRef.current = candles
    requestPendingRef.current = false

    if (prepended && priorRange) {
      chart.timeScale().setVisibleLogicalRange({
        from: priorRange.from + newPrefixCount,
        to: priorRange.to + newPrefixCount,
      })
    } else if (
      previous.length === 0 &&
      candles.length > 0
    ) {
      chart.timeScale().setVisibleLogicalRange({
        from: Math.max(0, candles.length - 90),
        to: candles.length + 5,
      })
    }
  }, [candles])

  // Ipinapakita ang verified SMA at EMA sa parehong chart instance.
  useLayoutEffect(() => {
    const chart = chartRef.current

    if (!chart) return

    const createdSeries: ISeriesApi<'Line'>[] = []

    const precision =
      Number.isInteger(pricePrecision) &&
      pricePrecision >= 2 &&
      pricePrecision <= 8
        ? pricePrecision
        : 2

    for (const overlay of movingAverageOverlays) {
      const lineSeries = chart.addSeries(
        LineSeries,
        {
          title: overlay.title,
          color: overlay.color,
          lineWidth: 2,

          priceScaleId: 'right',

          priceLineVisible: false,
          lastValueVisible: true,
          crosshairMarkerVisible: true,

          priceFormat: {
            type: 'price',
            precision,
            minMove: 10 ** -precision,
          },
        },
      )

      createdSeries.push(lineSeries)
      lineSeries.setData(overlay.data)
    }

    // Tinatanggal ang lumang overlays kapag nagbago ang analysis.
    return () => {
      if (chartRef.current !== chart) {
        return
      }

      for (const lineSeries of createdSeries) {
        chart.removeSeries(lineSeries)
      }
    }
  }, [
    movingAverageOverlays,
    pricePrecision,
  ])

  // Gumagawa ng synchronized RSI, MACD, at ATR panes sa iisang chart.
  useLayoutEffect(() => {
    const chart = chartRef.current

    if (!chart || indicatorPanes.length === 0) return

    const createdPanes: IPaneApi<Time>[] = []
    const precision =
      Number.isInteger(pricePrecision) &&
      pricePrecision >= 2 &&
      pricePrecision <= 8
        ? pricePrecision
        : 2

    const lineOptions = {
      lineWidth: 2 as const,
      priceScaleId: 'right',
      priceLineVisible: false,
      lastValueVisible: true,
      priceFormat: {
        type: 'price' as const,
        precision,
        minMove: 10 ** -precision,
      },
    }

    // Tinatanggal ang series at panes upang malinis pati ang shared data layer.
    function removeIndicatorPanes() {
      if (!chart || chartRef.current !== chart) return

      for (const pane of createdPanes.reverse()) {
        for (const series of pane.getSeries()) {
          chart.removeSeries(series)
        }
        chart.removePane(pane.paneIndex())
      }
    }

    try {
      for (const indicator of indicatorPanes) {
        const pane = chart.addPane(true)
        createdPanes.push(pane)
        pane.setStretchFactor(160)

        if (indicator.type === 'macd') {
          const histogram = pane.addSeries<'Histogram'>(HistogramSeries, {
            ...lineOptions,
            title: 'Histogram',
            base: 0,
            lastValueVisible: false,
          })
          histogram.setData(indicator.histogram)

          const macd = pane.addSeries<'Line'>(LineSeries, {
            ...lineOptions,
            title: indicator.title,
            color: '#38bdf8',
            // Isinasama ang zero sa scale kahit partial ang MACD history.
            autoscaleInfoProvider: (original: () => AutoscaleInfo | null) => {
              const info = original()
              if (!info?.priceRange) return info

              return {
                ...info,
                priceRange: {
                  minValue: Math.min(0, info.priceRange.minValue),
                  maxValue: Math.max(0, info.priceRange.maxValue),
                },
              }
            },
          })
          macd.setData(indicator.macd)

          const signal = pane.addSeries<'Line'>(LineSeries, {
            ...lineOptions,
            title: 'Signal',
            color: '#f59e0b',
          })
          signal.setData(indicator.signal)

          // Gumagamit ng series na may data para sa zero reference line.
          const baselineSeries = indicator.macd.some((point) => 'value' in point)
            ? macd
            : indicator.histogram.some((point) => 'value' in point)
              ? histogram
              : signal

          baselineSeries.createPriceLine({
            price: 0,
            color: '#65758b',
            lineWidth: 1,
            lineStyle: LineStyle.Solid,
            axisLabelVisible: false,
          })
        } else {
          const isRsi = indicator.type === 'rsi'
          const line = pane.addSeries<'Line'>(LineSeries, {
            ...lineOptions,
            title: indicator.title,
            color: isRsi ? '#a78bfa' : '#f59e0b',
            ...(isRsi && {
              priceFormat: { type: 'price', precision: 2, minMove: 0.01 },
              // Inilalagay ang RSI sa fixed na 0–100 autoscale range.
              autoscaleInfoProvider: () => ({
                priceRange: { minValue: 0, maxValue: 100 },
              }),
            }),
          })
          line.setData(indicator.data)

          if (isRsi) {
            line.priceScale().applyOptions({
              scaleMargins: { top: 0.08, bottom: 0.08 },
            })

            for (const price of [30, 70]) {
              line.createPriceLine({
                price,
                color: '#8174a5',
                lineWidth: 1,
                lineStyle: LineStyle.Dashed,
                axisLabelVisible: true,
              })
            }
          }
        }
      }

      chart.panes()[0].setStretchFactor(420)
    } catch (error) {
      removeIndicatorPanes()
      throw error
    }

    return removeIndicatorPanes
  }, [indicatorPanes, pricePrecision])

  // Ipinapakita ang confirmed swing points at candidate levels.
  useLayoutEffect(() => {
    const chart = chartRef.current
    const candleSeries = seriesRef.current

    if (!chart || !candleSeries) {
      return
    }

    const { markers, levels } = marketStructureOverlays

    if (markers.length === 0 && levels.length === 0) {
      return
    }

    // Gumagawa ng markers sa pangunahing candlestick series.
    const markerPlugin = createSeriesMarkers(candleSeries, markers)
    const createdLevels: ISeriesApi<'Line'>[] = []

    const precision =
      Number.isInteger(pricePrecision) &&
      pricePrecision >= 2 &&
      pricePrecision <= 8
        ? pricePrecision
        : 2

    // Gumagawa ng candidate support at resistance lines.
    for (const level of levels) {
      const lineSeries = chart.addSeries(
        LineSeries,
        {
          title: level.title,
          color: level.color,
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          priceScaleId: 'right',
          priceLineVisible: false,
          lastValueVisible: true,
          crosshairMarkerVisible: false,
          pointMarkersVisible: level.data.length === 1,
          priceFormat: {
            type: 'price',
            precision,
            minMove: 10 ** -precision,
          },
        },
        0,
      )

      createdLevels.push(lineSeries)
      lineSeries.setData(level.data)
    }

    // Tinatanggal ang lumang markers at levels kapag nagbago ang analysis.
    return () => {
      if (chartRef.current !== chart) {
        return
      }

      markerPlugin.detach()

      for (const lineSeries of createdLevels) {
        chart.removeSeries(lineSeries)
      }
    }
  }, [marketStructureOverlays, pricePrecision])

  // Ibinabalik ang viewport sa pinakabagong stored candles.
  function showLatestCandles() {
    chartRef.current
      ?.timeScale()
      .scrollToRealTime()
  }

  return (
    <div className="chart-shell">
      <div
        ref={containerRef}
        className="candlestick-chart"
        role="img"
        aria-label={
          indicatorPanes.length > 0
            ? `Historical OHLC chart with ${indicatorPanes.map((pane) => pane.title).join(', ')}${movingAverageOverlays.length > 0 ? ' and moving averages' : ''}`
            : movingAverageOverlays.length > 0
              ? 'Historical OHLC chart with moving averages'
              : 'Historical OHLC candlestick chart'
        }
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
