"""Deterministic market structure analysis."""

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Final

from app.technical_analysis.contracts import (
    AnalysisCandle,
    AnalysisDataset,
    ClassifiedSwingPoint,
    MarketStructureDirection,
    SwingClassification,
    SwingPoint,
    SwingType,
)
from app.technical_analysis.exceptions import (
    InvalidAnalysisInputError,
    InvalidAnalysisSpecError,
)
from app.technical_analysis.validation import (
    get_timeframe_duration,
    validate_dataset,
)

SWING_LEFT_CANDLES: Final[int] = 2
SWING_RIGHT_CANDLES: Final[int] = 2

MIN_SWING_CANDLES: Final[int] = SWING_LEFT_CANDLES + SWING_RIGHT_CANDLES + 1


def _is_swing_high(
    candle: AnalysisCandle,
    neighbors: tuple[AnalysisCandle, ...],
) -> bool:
    """Sinusuri kung mas mataas ang high kaysa sa lahat ng katabing candles."""

    return all(candle.high > neighbor.high for neighbor in neighbors)


def _is_swing_low(
    candle: AnalysisCandle,
    neighbors: tuple[AnalysisCandle, ...],
) -> bool:
    """Sinusuri kung mas mababa ang low kaysa sa lahat ng katabing candles."""

    return all(candle.low < neighbor.low for neighbor in neighbors)


def detect_swing_points(
    dataset: AnalysisDataset,
    *,
    as_of: datetime,
) -> tuple[SwingPoint, ...]:
    """Tinutukoy ang confirmed swing points hanggang sa analysis cutoff."""

    validate_dataset(dataset)

    # Sinisiguro na valid at UTC ang analysis cutoff.
    if (
        not isinstance(as_of, datetime)
        or as_of.tzinfo is None
        or as_of.utcoffset() != timedelta(0)
    ):
        raise InvalidAnalysisSpecError("Swing detection cutoff must be a UTC datetime.")

    duration = get_timeframe_duration(dataset.timeframe)

    eligible_candles: list[AnalysisCandle] = []

    # Isinasama lamang ang candles na complete na sa analysis cutoff.
    for candle in dataset.candles:
        try:
            available_at = candle.open_time + duration

        except OverflowError as exc:
            raise InvalidAnalysisInputError(
                "Candle completion timestamp is outside the supported datetime range."
            ) from exc

        if available_at > as_of:
            break

        eligible_candles.append(candle)

    # Kailangan ng minimum na limang completed candles.
    if len(eligible_candles) < MIN_SWING_CANDLES:
        return ()

    results: list[SwingPoint] = []

    # Hindi kasama ang boundary candles na kulang ang neighbors.
    for index in range(
        SWING_LEFT_CANDLES,
        len(eligible_candles) - SWING_RIGHT_CANDLES,
    ):
        candidate = eligible_candles[index]

        left_candles = eligible_candles[index - SWING_LEFT_CANDLES : index]

        right_candles = eligible_candles[index + 1 : index + SWING_RIGHT_CANDLES + 1]

        neighbors = tuple(left_candles + right_candles)

        # Confirmed lamang pagkatapos ng close ng huling right candle.
        confirmed_at = right_candles[-1].open_time + duration

        if _is_swing_high(candidate, neighbors):
            results.append(
                SwingPoint(
                    swing_type=SwingType.HIGH,
                    price=candidate.high,
                    pivot_open_time=candidate.open_time,
                    confirmed_at=confirmed_at,
                )
            )

        if _is_swing_low(candidate, neighbors):
            results.append(
                SwingPoint(
                    swing_type=SwingType.LOW,
                    price=candidate.low,
                    pivot_open_time=candidate.open_time,
                    confirmed_at=confirmed_at,
                )
            )

    return tuple(results)


def _validate_swing_point(point: SwingPoint) -> None:
    """Sinisiguro na valid ang swing point bago ito i-classify."""

    if not isinstance(point, SwingPoint):
        raise InvalidAnalysisInputError("Expected a SwingPoint.")

    if not isinstance(point.swing_type, SwingType):
        raise InvalidAnalysisInputError("Unsupported swing type.")

    if (
        not isinstance(point.price, Decimal)
        or not point.price.is_finite()
        or point.price <= 0
    ):
        raise InvalidAnalysisInputError(
            "Swing price must be a positive finite Decimal."
        )

    for timestamp in (
        point.pivot_open_time,
        point.confirmed_at,
    ):
        if (
            not isinstance(timestamp, datetime)
            or timestamp.tzinfo is None
            or timestamp.utcoffset() != timedelta(0)
        ):
            raise InvalidAnalysisInputError("Swing timestamps must be UTC datetimes.")

    if point.confirmed_at <= point.pivot_open_time:
        raise InvalidAnalysisInputError(
            "Swing confirmation must occur after the pivot."
        )


def _get_swing_classification(
    current: SwingPoint,
    previous: SwingPoint | None,
) -> SwingClassification:
    """Kinukumpara ang current swing sa previous swing ng parehong type."""

    # Unang swing ng isang type.
    if previous is None:
        return SwingClassification.INITIAL

    if current.swing_type == SwingType.HIGH:
        if current.price > previous.price:
            return SwingClassification.HIGHER_HIGH

        if current.price < previous.price:
            return SwingClassification.LOWER_HIGH

        return SwingClassification.EQUAL_HIGH

    if current.price > previous.price:
        return SwingClassification.HIGHER_LOW

    if current.price < previous.price:
        return SwingClassification.LOWER_LOW

    return SwingClassification.EQUAL_LOW


def classify_swing_points(
    swings: tuple[SwingPoint, ...],
) -> tuple[ClassifiedSwingPoint, ...]:
    """Nagbibigay ng classification sa bawat confirmed swing point."""

    if not isinstance(swings, tuple):
        raise InvalidAnalysisInputError("Swing points must be provided as a tuple.")

    results: list[ClassifiedSwingPoint] = []

    # Hiwalay ang latest swing high at latest swing low.
    previous_by_type: dict[SwingType, SwingPoint] = {}

    previous_point: SwingPoint | None = None

    for current in swings:
        _validate_swing_point(current)

        # Dapat chronological ang lahat ng swing points.
        if previous_point is not None:
            if (
                current.pivot_open_time < previous_point.pivot_open_time
                or current.confirmed_at < previous_point.confirmed_at
            ):
                raise InvalidAnalysisInputError("Swing points must be chronological.")

        previous = previous_by_type.get(current.swing_type)

        # Hindi allowed ang duplicate pivot ng parehong swing type.
        if previous is not None and current.pivot_open_time <= previous.pivot_open_time:
            raise InvalidAnalysisInputError(
                "Swing points of the same type must have "
                "unique and increasing pivot timestamps."
            )

        classification = _get_swing_classification(
            current,
            previous,
        )

        results.append(
            ClassifiedSwingPoint(
                point=current,
                classification=classification,
            )
        )

        # Ginagawang reference ang current swing para sa susunod.
        previous_by_type[current.swing_type] = current

        previous_point = current

    return tuple(results)


def classify_market_structure(
    swings: tuple[ClassifiedSwingPoint, ...],
) -> MarketStructureDirection:
    """Tinutukoy ang market structure gamit ang latest classified swings.

    Ang input ay dapat chronological at validated na output
    ng classify_swing_points().
    """

    latest_high: SwingClassification | None = None
    latest_low: SwingClassification | None = None

    # Hinahanap ang pinakabagong high at low classifications.
    for swing in reversed(swings):
        if swing.point.swing_type == SwingType.HIGH and latest_high is None:
            latest_high = swing.classification

        elif swing.point.swing_type == SwingType.LOW and latest_low is None:
            latest_low = swing.classification

        # Hindi na kailangang mag-scan kapag nahanap na ang dalawa.
        if latest_high is not None and latest_low is not None:
            break

    # Bullish kapag Higher High at Higher Low.
    if (
        latest_high == SwingClassification.HIGHER_HIGH
        and latest_low == SwingClassification.HIGHER_LOW
    ):
        return MarketStructureDirection.BULLISH

    # Bearish kapag Lower High at Lower Low.
    if (
        latest_high == SwingClassification.LOWER_HIGH
        and latest_low == SwingClassification.LOWER_LOW
    ):
        return MarketStructureDirection.BEARISH

    # Undetermined kapag mixed o insufficient ang evidence.
    return MarketStructureDirection.UNDETERMINED
