from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.technical_analysis.contracts import (
    ClassifiedSwingPoint,
    SwingClassification,
    SwingPoint,
    SwingType,
)
from app.technical_analysis.exceptions import (
    InvalidAnalysisInputError,
)
from app.technical_analysis.market_structure import (
    classify_swing_points,
)

BASE_TIME = datetime(2026, 12, 1, tzinfo=UTC)


def make_swing(
    swing_type: SwingType,
    price: str,
    offset: int,
) -> SwingPoint:
    """Gumagawa ng sample confirmed swing point para sa tests."""

    return SwingPoint(
        swing_type=swing_type,
        price=Decimal(price),
        pivot_open_time=BASE_TIME + timedelta(minutes=offset),
        confirmed_at=BASE_TIME + timedelta(minutes=offset + 3),
    )


def test_empty_swing_points():
    """Sinisiguro na empty result kapag walang swing points."""

    assert classify_swing_points(()) == ()


@pytest.mark.parametrize(
    "swing_type",
    (SwingType.HIGH, SwingType.LOW),
)
def test_first_swing_is_initial(swing_type):
    """Sinisiguro na INITIAL ang unang swing ng bawat type."""

    swing = make_swing(swing_type, "2050", 2)

    results = classify_swing_points((swing,))

    assert results == (
        ClassifiedSwingPoint(
            point=swing,
            classification=SwingClassification.INITIAL,
        ),
    )


@pytest.mark.parametrize(
    ("swing_type", "current_price", "expected"),
    (
        (
            SwingType.HIGH,
            "2070",
            SwingClassification.HIGHER_HIGH,
        ),
        (
            SwingType.HIGH,
            "2030",
            SwingClassification.LOWER_HIGH,
        ),
        (
            SwingType.HIGH,
            "2050",
            SwingClassification.EQUAL_HIGH,
        ),
        (
            SwingType.LOW,
            "2070",
            SwingClassification.HIGHER_LOW,
        ),
        (
            SwingType.LOW,
            "2030",
            SwingClassification.LOWER_LOW,
        ),
        (
            SwingType.LOW,
            "2050",
            SwingClassification.EQUAL_LOW,
        ),
    ),
)
def test_swing_classification(
    swing_type,
    current_price,
    expected,
):
    """Sinusuri ang lahat ng supported swing classifications."""

    swings = (
        make_swing(swing_type, "2050", 2),
        make_swing(swing_type, current_price, 6),
    )

    results = classify_swing_points(swings)

    assert results[0].classification == (SwingClassification.INITIAL)

    assert results[1].classification == expected


def test_independent_high_and_low_references():
    """Sinisiguro na hiwalay ang comparison ng highs at lows."""

    swings = (
        make_swing(SwingType.HIGH, "2050", 2),
        make_swing(SwingType.LOW, "2020", 6),
        make_swing(SwingType.HIGH, "2070", 10),
        make_swing(SwingType.LOW, "2040", 14),
        make_swing(SwingType.HIGH, "2060", 18),
        make_swing(SwingType.LOW, "2010", 22),
    )

    results = classify_swing_points(swings)

    assert tuple(result.classification for result in results) == (
        SwingClassification.INITIAL,
        SwingClassification.INITIAL,
        SwingClassification.HIGHER_HIGH,
        SwingClassification.HIGHER_LOW,
        SwingClassification.LOWER_HIGH,
        SwingClassification.LOWER_LOW,
    )


def test_consecutive_swings_of_same_type():
    """Sinisiguro na gumagana kahit hindi alternating ang highs at lows."""

    swings = (
        make_swing(SwingType.HIGH, "2050", 2),
        make_swing(SwingType.HIGH, "2070", 6),
        make_swing(SwingType.HIGH, "2060", 10),
    )

    results = classify_swing_points(swings)

    assert tuple(result.classification for result in results) == (
        SwingClassification.INITIAL,
        SwingClassification.HIGHER_HIGH,
        SwingClassification.LOWER_HIGH,
    )


def test_equal_swing_updates_reference():
    """Sinisiguro na latest same-type swing ang ginagamit na reference."""

    swings = (
        make_swing(SwingType.HIGH, "2050", 2),
        make_swing(SwingType.HIGH, "2070", 6),
        make_swing(SwingType.HIGH, "2070", 10),
        make_swing(SwingType.HIGH, "2060", 14),
    )

    results = classify_swing_points(swings)

    assert tuple(result.classification for result in results) == (
        SwingClassification.INITIAL,
        SwingClassification.HIGHER_HIGH,
        SwingClassification.EQUAL_HIGH,
        SwingClassification.LOWER_HIGH,
    )


def test_dual_swing_at_same_timestamp():
    """Sinisiguro na allowed ang high at low sa iisang pivot timestamp."""

    swings = (
        make_swing(SwingType.HIGH, "2050", 2),
        make_swing(SwingType.LOW, "2020", 2),
        make_swing(SwingType.HIGH, "2070", 6),
        make_swing(SwingType.LOW, "2010", 6),
    )

    results = classify_swing_points(swings)

    assert tuple(result.classification for result in results) == (
        SwingClassification.INITIAL,
        SwingClassification.INITIAL,
        SwingClassification.HIGHER_HIGH,
        SwingClassification.LOWER_LOW,
    )


def test_decimal_precision_is_preserved():
    """Sinisiguro na exact ang price comparison gamit ang Decimal."""

    swings = (
        make_swing(SwingType.HIGH, "2000", 2),
        make_swing(
            SwingType.HIGH,
            "2000.0000000000001",
            6,
        ),
    )

    results = classify_swing_points(swings)

    assert results[1].classification == (SwingClassification.HIGHER_HIGH)


def test_original_swing_points_are_preserved():
    """Sinisiguro na retained ang original price at timestamps."""

    swings = (
        make_swing(SwingType.HIGH, "2050", 2),
        make_swing(SwingType.LOW, "2020", 6),
    )

    results = classify_swing_points(swings)

    assert tuple(result.point for result in results) == swings


def test_prefix_invariance():
    """Sinisiguro na hindi binabago ng future swings ang past results."""

    original = (
        make_swing(SwingType.HIGH, "2050", 2),
        make_swing(SwingType.LOW, "2020", 6),
        make_swing(SwingType.HIGH, "2070", 10),
    )

    extended = original + (
        make_swing(SwingType.LOW, "2040", 14),
        make_swing(SwingType.HIGH, "2060", 18),
    )

    original_results = classify_swing_points(original)

    extended_results = classify_swing_points(extended)

    assert extended_results[: len(original)] == original_results


def test_reject_out_of_order_swings():
    """Sinisiguro na rejected ang non-chronological swing points."""

    swings = (
        make_swing(SwingType.HIGH, "2070", 10),
        make_swing(SwingType.HIGH, "2050", 2),
    )

    with pytest.raises(InvalidAnalysisInputError):
        classify_swing_points(swings)


def test_reject_duplicate_same_type_swing():
    """Sinisiguro na rejected ang duplicate same-type pivot."""

    swing = make_swing(SwingType.HIGH, "2050", 2)

    with pytest.raises(InvalidAnalysisInputError):
        classify_swing_points((swing, swing))


def test_reject_out_of_order_confirmation():
    """Sinisiguro na chronological din ang confirmation timestamps."""

    first = make_swing(SwingType.HIGH, "2050", 2)

    first = replace(
        first,
        confirmed_at=BASE_TIME + timedelta(minutes=20),
    )

    second = make_swing(SwingType.LOW, "2020", 6)

    with pytest.raises(InvalidAnalysisInputError):
        classify_swing_points((first, second))


@pytest.mark.parametrize(
    "price",
    (
        Decimal("0"),
        Decimal("-1"),
        Decimal("NaN"),
        Decimal("Infinity"),
        2050.0,
    ),
)
def test_reject_invalid_swing_price(price):
    """Sinisiguro na valid Decimal price lamang ang tinatanggap."""

    swing = make_swing(SwingType.HIGH, "2050", 2)

    invalid = replace(swing, price=price)

    with pytest.raises(InvalidAnalysisInputError):
        classify_swing_points((invalid,))


def test_reject_invalid_swing_type():
    """Sinisiguro na valid SwingType lamang ang tinatanggap."""

    swing = make_swing(SwingType.HIGH, "2050", 2)

    invalid = replace(swing, swing_type="invalid")

    with pytest.raises(InvalidAnalysisInputError):
        classify_swing_points((invalid,))


def test_reject_invalid_confirmation_timestamp():
    """Sinisiguro na confirmed pagkatapos ng pivot ang swing."""

    swing = make_swing(SwingType.HIGH, "2050", 2)

    invalid = replace(
        swing,
        confirmed_at=swing.pivot_open_time,
    )

    with pytest.raises(InvalidAnalysisInputError):
        classify_swing_points((invalid,))


def test_reject_non_utc_timestamp():
    """Sinisiguro na hindi tinatanggap ang naive timestamps."""

    swing = make_swing(SwingType.HIGH, "2050", 2)

    invalid = replace(
        swing,
        pivot_open_time=datetime(2026, 12, 1),
    )

    with pytest.raises(InvalidAnalysisInputError):
        classify_swing_points((invalid,))


def test_reject_invalid_swing_object():
    """Sinisiguro na SwingPoint objects lamang ang tinatanggap."""

    with pytest.raises(InvalidAnalysisInputError):
        classify_swing_points((None,))


def test_reject_mutable_input_collection():
    """Sinisiguro na tuple ang input collection."""

    swing = make_swing(SwingType.HIGH, "2050", 2)

    with pytest.raises(InvalidAnalysisInputError):
        classify_swing_points([swing])


def test_classified_swing_point_is_immutable():
    """Sinisiguro na immutable ang classified swing result."""

    swing = make_swing(SwingType.HIGH, "2050", 2)

    result = classify_swing_points((swing,))[0]

    with pytest.raises(FrozenInstanceError):
        result.classification = SwingClassification.HIGHER_HIGH
