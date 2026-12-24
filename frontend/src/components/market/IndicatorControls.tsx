import type {
  TechnicalAnalysisState,
} from '../../hooks/useTechnicalAnalysis'

import {
  DEFAULT_INDICATOR_SELECTION,
  INDICATOR_OPTIONS,
} from '../../utils/indicatorSettings'

import type {
  IndicatorSelection,
  IndicatorSelectionKey,
} from '../../utils/indicatorSettings'

import {
  getIndicatorId,
} from '../../services/technicalAnalysisApi'

interface IndicatorControlsProps {
  selection: IndicatorSelection

  analysisState: TechnicalAnalysisState

  onChange: (
    key: IndicatorSelectionKey,
    enabled: boolean,
  ) => void

  onReset: () => void
}

// Ginagawang readable ang backend availability status.
function formatAvailability(
  value: string,
): string {
  const formatted = value.replace(/_/g, ' ')

  return (
    formatted.charAt(0).toUpperCase() +
    formatted.slice(1)
  )
}

// Tinutukoy ang status ng bawat indicator.
function getIndicatorStatus(
  enabled: boolean,
  state: TechnicalAnalysisState,
  availability?: string,
): string {
  if (!enabled) {
    return 'Off'
  }

  switch (state.status) {
    case 'idle':
      return 'Waiting for data'

    case 'loading':
      return 'Calculating'

    case 'error':
      return 'Analysis failed'

    case 'success':
      return availability
        ? formatAvailability(availability)
        : 'Unavailable'
  }
}

// Ipinapakita ang controls at status ng bawat indicator.
export function IndicatorControls({
  selection,
  analysisState,
  onChange,
  onReset,
}: IndicatorControlsProps) {
  const analysis =
    analysisState.status === 'success'
      ? analysisState.data
      : null

  const isDefaultSelection =
    INDICATOR_OPTIONS.every(
      (option) =>
        selection[option.key] ===
        DEFAULT_INDICATOR_SELECTION[option.key],
    ) &&
    selection.marketStructure ===
      DEFAULT_INDICATOR_SELECTION.marketStructure

  return (
    <div className="indicator-controls">
      <div className="indicator-controls-heading">
        <h3>Indicators</h3>

        <button
          type="button"
          className="indicator-reset-button"
          onClick={onReset}
          disabled={isDefaultSelection}
        >
          Reset
        </button>
      </div>

      <fieldset className="indicator-selection">
        <legend>Select indicators</legend>

        {INDICATOR_OPTIONS.map((option) => {
          const result = analysis?.indicators.find(
            (indicator) =>
              indicator.indicator_id ===
              getIndicatorId(option.request),
          )

          const status = getIndicatorStatus(
            selection[option.key],
            analysisState,
            result?.availability,
          )

          return (
            <div
              key={option.key}
              className="indicator-option"
            >
              <label className="indicator-option-label">
                <input
                  type="checkbox"
                  checked={selection[option.key]}
                  onChange={(event) =>
                    onChange(
                      option.key,
                      event.target.checked,
                    )
                  }
                />

                <span
                  className="indicator-color-dot"
                  style={{
                    backgroundColor: option.color,
                  }}
                  aria-hidden="true"
                />

                <span>{option.label}</span>
              </label>

              <span
                className="indicator-option-status"
                data-status={status}
              >
                {status}
              </span>

              {selection[option.key] && result && (
                <small className="indicator-warmup">
                  Warm-up: {result.metadata.warmup_used}
                  {' / '}
                  {result.metadata.warmup_requested}
                </small>
              )}
            </div>
          )
        })}

        <div className="indicator-option">
          <label className="indicator-option-label">
            <input
              type="checkbox"
              checked={selection.marketStructure}
              onChange={(event) =>
                onChange(
                  'marketStructure',
                  event.target.checked,
                )
              }
            />

            <span
              className="indicator-color-dot"
              style={{
                backgroundColor: '#94a3b8',
              }}
              aria-hidden="true"
            />

            <span>Market Structure</span>
          </label>

          <span
            className="indicator-option-status"
            data-status={getIndicatorStatus(
              selection.marketStructure,
              analysisState,
              analysis?.market_structure?.availability,
            )}
          >
            {getIndicatorStatus(
              selection.marketStructure,
              analysisState,
              analysis?.market_structure?.availability,
            )}
          </span>
        </div>
      </fieldset>
    </div>
  )
}