"""Unit tests para sa economic domain contracts."""

from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.economic_context.contracts import (
    EconomicCountry,
    EconomicEvent,
    EconomicEventStatus,
    EconomicEventType,
    EconomicIndicator,
    EconomicNewsArticle,
    EconomicNewsCategory,
    EconomicObservation,
    EconomicProvenance,
    EconomicTimestamp,
    EconomicUnit,
    EconomicValueType,
    TimestampPrecision,
)
from app.economic_context.exceptions import (
    InvalidEconomicContractError,
)


@pytest.fixture
def provenance() -> EconomicProvenance:
    """Gumagawa ng sample source information para sa tests."""

    return EconomicProvenance(
        provider_code="bls",
        publisher="Bureau of Labor Statistics",
        retrieved_at=datetime(
            2026,
            12,
            10,
            14,
            0,
            tzinfo=timezone.utc,
        ),
        source_url="https://www.bls.gov/",
    )


def test_timestamp_normalizes_to_utc() -> None:
    """Tinitiyak na kino-convert ang aware timestamp sa UTC."""

    eastern = timezone(timedelta(hours=-5))

    timestamp = EconomicTimestamp(
        value=datetime(
            2026,
            12,
            10,
            8,
            30,
            tzinfo=eastern,
        ),
        precision=TimestampPrecision.MINUTE,
    )

    assert timestamp.value == datetime(
        2026,
        12,
        10,
        13,
        30,
        tzinfo=timezone.utc,
    )


def test_naive_timestamp_is_rejected() -> None:
    """Tinitiyak na rejected ang datetime na walang timezone."""

    with pytest.raises(InvalidEconomicContractError):
        EconomicTimestamp(
            value=datetime(2026, 12, 10, 8, 30),
            precision=TimestampPrecision.MINUTE,
        )


def test_date_only_timestamp() -> None:
    """Tinitiyak na hindi ginagawang exact time ang date."""

    timestamp = EconomicTimestamp(
        value=date(2026, 12, 10),
        precision=TimestampPrecision.DATE_ONLY,
    )

    assert timestamp.value == date(2026, 12, 10)
    assert not isinstance(timestamp.value, datetime)


def test_unknown_timestamp() -> None:
    """Tinitiyak na walang fabricated timestamp."""

    timestamp = EconomicTimestamp()

    assert timestamp.value is None
    assert timestamp.precision == TimestampPrecision.UNKNOWN


def test_unknown_timestamp_rejects_value() -> None:
    """Tinitiyak na consistent ang unknown precision."""

    with pytest.raises(InvalidEconomicContractError):
        EconomicTimestamp(
            value=date(2026, 12, 10),
            precision=TimestampPrecision.UNKNOWN,
        )


def test_minute_precision_rejects_seconds() -> None:
    """Tinitiyak na consistent ang minute precision."""

    with pytest.raises(InvalidEconomicContractError):
        EconomicTimestamp(
            value=datetime(
                2026,
                12,
                10,
                13,
                30,
                45,
                tzinfo=timezone.utc,
            ),
            precision=TimestampPrecision.MINUTE,
        )


def test_valid_economic_event(
    provenance: EconomicProvenance,
) -> None:
    """Tinitiyak na valid ang monthly CPI event."""

    event = EconomicEvent(
        event_key="us-cpi-2026-11",
        event_type=EconomicEventType.CPI_RELEASE,
        country=EconomicCountry.US,
        title="US Consumer Price Index",
        status=EconomicEventStatus.RELEASED,
        reference_period=date(2026, 11, 1),
        provenance=provenance,
    )

    assert event.event_type == EconomicEventType.CPI_RELEASE
    assert event.reference_period == date(2026, 11, 1)


def test_monthly_event_requires_reference_period(
    provenance: EconomicProvenance,
) -> None:
    """Tinitiyak na required ang period ng monthly release."""

    with pytest.raises(InvalidEconomicContractError):
        EconomicEvent(
            event_key="us-cpi-2026-11",
            event_type=EconomicEventType.CPI_RELEASE,
            country=EconomicCountry.US,
            title="US CPI",
            status=EconomicEventStatus.SCHEDULED,
            provenance=provenance,
        )


@pytest.mark.parametrize(
    "value",
    [
        Decimal("0"),
        Decimal("-0.2"),
        Decimal("3.2"),
    ],
)
def test_valid_cpi_observation(
    value: Decimal,
    provenance: EconomicProvenance,
) -> None:
    """Tinitiyak na valid ang negative, zero at positive CPI."""

    observation = EconomicObservation(
        event_key="us-cpi-2026-11",
        indicator=EconomicIndicator.CPI_MOM,
        value_type=EconomicValueType.ACTUAL,
        value=value,
        reference_period=date(2026, 11, 1),
        provenance=provenance,
    )

    assert observation.value == value
    assert observation.unit == EconomicUnit.PERCENT


@pytest.mark.parametrize(
    "value",
    [
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
    ],
)
def test_nonfinite_values_are_rejected(
    value: Decimal,
    provenance: EconomicProvenance,
) -> None:
    """Tinitiyak na rejected ang invalid numerical values."""

    with pytest.raises(InvalidEconomicContractError):
        EconomicObservation(
            event_key="us-cpi-2026-11",
            indicator=EconomicIndicator.CPI_YOY,
            value_type=EconomicValueType.ACTUAL,
            value=value,
            reference_period=date(2026, 11, 1),
            provenance=provenance,
        )


def test_negative_nfp_is_valid(
    provenance: EconomicProvenance,
) -> None:
    """Tinitiyak na valid ang pagbaba ng payroll employment."""

    observation = EconomicObservation(
        event_key="us-nfp-2026-11",
        indicator=EconomicIndicator.NFP_CHANGE,
        value_type=EconomicValueType.ACTUAL,
        value=Decimal("-25000"),
        reference_period=date(2026, 11, 1),
        provenance=provenance,
    )

    assert observation.value == Decimal("-25000")
    assert observation.unit == EconomicUnit.JOBS


def test_fractional_jobs_are_rejected(
    provenance: EconomicProvenance,
) -> None:
    """Tinitiyak na whole jobs ang normalized NFP value."""

    with pytest.raises(InvalidEconomicContractError):
        EconomicObservation(
            event_key="us-nfp-2026-11",
            indicator=EconomicIndicator.NFP_CHANGE,
            value_type=EconomicValueType.ACTUAL,
            value=Decimal("25.5"),
            reference_period=date(2026, 11, 1),
            provenance=provenance,
        )


def test_empty_provider_code_is_rejected(
    provenance: EconomicProvenance,
) -> None:
    """Tinitiyak na identifiable ang source provider."""

    with pytest.raises(InvalidEconomicContractError):
        replace(provenance, provider_code=" ")


def test_valid_news_article(
    provenance: EconomicProvenance,
) -> None:
    """Tinitiyak na may source information ang news article."""

    article = EconomicNewsArticle(
        headline="Consumer Price Index Release",
        category=EconomicNewsCategory.INFLATION,
        provenance=provenance,
    )

    assert article.category == EconomicNewsCategory.INFLATION
    assert article.provenance.provider_code == "bls"


def test_news_requires_source_url(
    provenance: EconomicProvenance,
) -> None:
    """Tinitiyak na may original source link ang news."""

    with pytest.raises(InvalidEconomicContractError):
        EconomicNewsArticle(
            headline="Economic announcement",
            category=EconomicNewsCategory.OTHER,
            provenance=replace(
                provenance,
                source_url=None,
            ),
        )
