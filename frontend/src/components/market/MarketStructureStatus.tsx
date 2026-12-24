import type {
  TechnicalAnalysisResponse,
} from '../../types/technicalAnalysis'

import {
  getSwingLabel,
  selectRecentCandidateLevels,
} from '../../utils/marketStructureOverlays'

type MarketStructure = NonNullable<
  TechnicalAnalysisResponse['market_structure']
>

type SwingEvent = MarketStructure['events'][number]

interface MarketStructureStatusProps {
  structure: MarketStructure
}

interface SwingDetailsProps {
  label: string
  event: SwingEvent | null
}

// Kino-convert ang timestamp sa readable UTC format.
function formatUtc(value: string): string {
  const timestamp = new Date(value)

  if (Number.isNaN(timestamp.getTime())) {
    return 'Invalid timestamp'
  }

  return new Intl.DateTimeFormat('en-GB', {
    timeZone: 'UTC',
    dateStyle: 'medium',
    timeStyle: 'short',
  }).format(timestamp) + ' UTC'
}

// Ipinapakita ang detalye ng pinakahuling confirmed swing.
function SwingDetails({
  label,
  event,
}: SwingDetailsProps) {
  return (
    <div>
      <p>
        <strong>{label}</strong>
      </p>

      {!event ? (
        <p>Not available</p>
      ) : (
        <>
          <p>
            {getSwingLabel(event)} · {event.price}
          </p>

          <p>
            Pivot: {formatUtc(event.pivot_open_time)}
          </p>

          <p>
            Confirmed: {formatUtc(event.available_at)}
          </p>
        </>
      )}
    </div>
  )
}

// Ipinapakita ang backend-reported market structure status.
export function MarketStructureStatus({
  structure,
}: MarketStructureStatusProps) {
  const { state } = structure

  // Pinipili lamang ang pinakabagong candidate levels.
  const displayedLevels =
    selectRecentCandidateLevels(structure)

  return (
    <div>
      <h3>Market Structure</h3>

      <p>
        Direction:{' '}
        <strong>
          {state.trend.toUpperCase()}
        </strong>
      </p>

      <p>
        Availability:{' '}
        {structure.availability.replace(/_/g, ' ')}
      </p>

      <p>
        As of: {formatUtc(state.as_of)}
      </p>

      <SwingDetails
        label="Latest swing high"
        event={state.latest_swing_high}
      />

      <SwingDetails
        label="Latest swing low"
        event={state.latest_swing_low}
      />

      <p>
        Chart markers identify historical pivots
        that were confirmed later.
      </p>

      {displayedLevels.length > 0 && (
        <>
          <h3>Recent Candidate Levels</h3>

          <p>
            Showing {displayedLevels.length} of{' '}
            {structure.candidate_levels.length}{' '}
            candidate levels.
          </p>

          <ul>
            {displayedLevels.map((level) => (
              <li
                key={[
                  level.type,
                  level.price,
                  level.source_pivot_open_time,
                  level.available_at,
                ].join(':')}
              >
                {level.type === 'support'
                  ? 'Support'
                  : 'Resistance'}
                {': '}
                {level.price}

                <p>
                  Available from:{' '}
                  {formatUtc(level.available_at)}
                </p>
              </li>
            ))}
          </ul>
        </>
      )}

      {structure.warnings.length > 0 && (
        <>
          <h3>Data Quality Warnings</h3>

          <ul>
            {structure.warnings.map(
              (warning, index) => (
                <li
                  key={`${warning.code}-${index}`}
                >
                  {warning.message}
                </li>
              ),
            )}
          </ul>
        </>
      )}
    </div>
  )
}