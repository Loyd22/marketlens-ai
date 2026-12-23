"""Deterministic candidate support and resistance derivation."""

from datetime import datetime, timedelta

from app.technical_analysis.contracts import (
    CandidateLevel,
    LevelType,
    SwingPoint,
    SwingType,
)
from app.technical_analysis.exceptions import (
    InvalidAnalysisInputError,
    InvalidAnalysisSpecError,
)


def derive_candidate_levels(
    swings: tuple[SwingPoint, ...],
    *,
    as_of: datetime,
) -> tuple[CandidateLevel, ...]:
    """Gumagawa ng candidate levels mula sa confirmed swing points.

    Ang swings ay dapat validated at chronological na output
    ng detect_swing_points().
    """

    if (
        not isinstance(as_of, datetime)
        or as_of.tzinfo is None
        or as_of.utcoffset() != timedelta(0)
    ):
        raise InvalidAnalysisSpecError("Candidate level cutoff must be a UTC datetime.")

    results: list[CandidateLevel] = []

    for swing in swings:
        # Hindi isinasama ang levels na hindi pa available sa cutoff.
        if swing.confirmed_at > as_of:
            continue

        # Swing high ang pinagmumulan ng resistance.
        if swing.swing_type == SwingType.HIGH:
            level_type = LevelType.RESISTANCE

        # Swing low ang pinagmumulan ng support.
        elif swing.swing_type == SwingType.LOW:
            level_type = LevelType.SUPPORT

        else:
            raise InvalidAnalysisInputError("Unsupported swing type.")

        # Pinapanatili ang original price at source timestamps.
        results.append(
            CandidateLevel(
                type=level_type,
                price=swing.price,
                source_pivot_open_time=swing.pivot_open_time,
                available_at=swing.confirmed_at,
            )
        )

    return tuple(results)
