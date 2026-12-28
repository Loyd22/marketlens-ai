"""Unit tests para sa economic batch normalization."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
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
    EconomicValueType,
    TimestampPrecision,
)
from app.economic_context.exceptions import (
    EconomicDataConflictError,
    InvalidEconomicContractError,
)
from app.economic_context.provider_contracts import (
    EconomicProviderBatch,
    EconomicProviderCapability,
    EconomicProviderRequest,
    ProviderCoverage,
    ProviderEventRecord,
    ProviderNewsRecord,
    ProviderObservationRecord,
)
from app.services.economic_batch_normalization_service import (
    EconomicBatchNormalizationService,
)

RETRIEVED_AT = datetime(2026, 3, 12, 15, tzinfo=UTC)

REFERENCE_PERIOD = date(2026, 2, 1)

EVENT_KEY = "us:cpi_release:2026-02"


def make_provenance() -> EconomicProvenance:
    """Gumawa ng synthetic source information."""

    return EconomicProvenance(
        provider_code="bls",
        publisher="U.S. Bureau of Labor Statistics",
        retrieved_at=RETRIEVED_AT,
        source_url="https://www.bls.gov/test.htm",
    )


def make_request(
    capability: EconomicProviderCapability,
) -> EconomicProviderRequest:
    """Gumawa ng valid provider request."""

    return EconomicProviderRequest(
        capability=capability,
        requested_start=RETRIEVED_AT - timedelta(days=30),
        requested_end=RETRIEVED_AT + timedelta(days=30),
    )


def make_event() -> EconomicEvent:
    """Gumawa ng synthetic CPI event."""

    return EconomicEvent(
        event_key=EVENT_KEY,
        event_type=EconomicEventType.CPI_RELEASE,
        country=EconomicCountry.US,
        title="Synthetic CPI Release",
        status=EconomicEventStatus.SCHEDULED,
        reference_period=REFERENCE_PERIOD,
        provenance=make_provenance(),
        scheduled_at=EconomicTimestamp(
            value=RETRIEVED_AT + timedelta(days=1),
            precision=TimestampPrecision.SECOND,
        ),
    )


def make_observation(
    value: Decimal = Decimal("3.1"),
) -> EconomicObservation:
    """Gumawa ng synthetic CPI observation."""

    return EconomicObservation(
        event_key=EVENT_KEY,
        indicator=EconomicIndicator.CPI_YOY,
        value_type=EconomicValueType.ACTUAL,
        value=value,
        reference_period=REFERENCE_PERIOD,
        provenance=make_provenance(),
    )


def make_calendar_batch(
    *records: ProviderEventRecord,
) -> EconomicProviderBatch:
    """Gumawa ng calendar batch para sa tests."""

    return EconomicProviderBatch(
        provider_code="bls",
        request=make_request(EconomicProviderCapability.CALENDAR),
        coverage=ProviderCoverage.COMPLETE,
        events=tuple(records),
    )


def make_observation_batch(
    *records: ProviderObservationRecord,
) -> EconomicProviderBatch:
    """Gumawa ng observation batch para sa tests."""

    return EconomicProviderBatch(
        provider_code="bls",
        request=make_request(EconomicProviderCapability.OBSERVATIONS),
        coverage=ProviderCoverage.COMPLETE,
        observations=tuple(records),
    )


def test_future_scheduled_event_is_allowed() -> None:
    """Valid ang upcoming economic event."""

    record = ProviderEventRecord(
        data=make_event(),
        version_key="schedule-v1:test",
    )

    result = EconomicBatchNormalizationService().normalize(make_calendar_batch(record))

    assert result.events == (record,)


def test_preserve_event_version_key() -> None:
    """Hindi dapat baguhin ang existing provider version identity."""

    record = ProviderEventRecord(
        data=make_event(),
        version_key="schedule-v1:original",
    )

    result = EconomicBatchNormalizationService().normalize(make_calendar_batch(record))

    assert result.events[0].version_key == ("schedule-v1:original")


def test_normalize_decimal_without_precision_loss() -> None:
    """Gawing database-compatible ang exact Decimal value."""

    record = ProviderObservationRecord(
        data=make_observation(Decimal("3.1")),
        version_key="observation-v1:test",
    )

    result = EconomicBatchNormalizationService().normalize(
        make_observation_batch(record)
    )

    value = result.observations[0].data.value

    assert value == Decimal("3.1")
    assert str(value) == "3.10000000"

    assert result.observations[0].version_key == (record.version_key)


def test_reject_decimal_precision_loss() -> None:
    """Huwag mag-round nang tahimik ang economic value."""

    record = ProviderObservationRecord(
        data=make_observation(Decimal("3.123456789")),
        version_key="observation-v1:test",
    )

    with pytest.raises(InvalidEconomicContractError):
        EconomicBatchNormalizationService().normalize(make_observation_batch(record))


def test_allow_identical_duplicate_versions() -> None:
    """Parehong identity at content ay valid duplicate."""

    record = ProviderObservationRecord(
        data=make_observation(),
        version_key="observation-v1:test",
    )

    result = EconomicBatchNormalizationService().normalize(
        make_observation_batch(
            record,
            record,
        )
    )

    assert len(result.observations) == 2


def test_retrieval_time_is_not_a_revision() -> None:
    """Hindi bagong content ang pagbabago ng retrieval time."""

    observation = make_observation()

    first = ProviderObservationRecord(
        data=observation,
        version_key="observation-v1:test",
    )

    second = replace(
        first,
        data=replace(
            observation,
            provenance=replace(
                observation.provenance,
                retrieved_at=(RETRIEVED_AT + timedelta(hours=1)),
            ),
        ),
    )

    result = EconomicBatchNormalizationService().normalize(
        make_observation_batch(
            first,
            second,
        )
    )

    assert len(result.observations) == 2


def test_reject_conflicting_observation_version() -> None:
    """Parehong version key ay hindi dapat may ibang value."""

    first = ProviderObservationRecord(
        data=make_observation(Decimal("3.1")),
        version_key="observation-v1:test",
    )

    second = ProviderObservationRecord(
        data=make_observation(Decimal("3.2")),
        version_key="observation-v1:test",
    )

    with pytest.raises(EconomicDataConflictError):
        EconomicBatchNormalizationService().normalize(
            make_observation_batch(
                first,
                second,
            )
        )


def test_allow_distinct_observation_revisions() -> None:
    """Panatilihin ang magkaibang valid economic versions."""

    first = ProviderObservationRecord(
        data=make_observation(Decimal("3.1")),
        version_key="observation-v1:first",
    )

    second = ProviderObservationRecord(
        data=make_observation(Decimal("3.2")),
        version_key="observation-v1:revision",
    )

    result = EconomicBatchNormalizationService().normalize(
        make_observation_batch(
            first,
            second,
        )
    )

    assert len(result.observations) == 2


def test_reject_future_release_timestamp() -> None:
    """Hindi maaaring released na ang future economic event."""

    event = replace(
        make_event(),
        status=EconomicEventStatus.RELEASED,
        released_at=EconomicTimestamp(
            value=RETRIEVED_AT + timedelta(days=1),
            precision=TimestampPrecision.SECOND,
        ),
    )

    record = ProviderEventRecord(
        data=event,
        version_key="release-v1:test",
    )

    with pytest.raises(InvalidEconomicContractError):
        EconomicBatchNormalizationService().normalize(make_calendar_batch(record))


def test_reject_missing_source_url() -> None:
    """Hindi dapat mawala ang official source attribution."""

    event = make_event()

    event = replace(
        event,
        provenance=replace(
            event.provenance,
            source_url=None,
        ),
    )

    record = ProviderEventRecord(
        data=event,
        version_key="schedule-v1:test",
    )

    with pytest.raises(InvalidEconomicContractError):
        EconomicBatchNormalizationService().normalize(make_calendar_batch(record))


def test_reject_conflicting_monthly_identity() -> None:
    """Isang stable identity lamang kada monthly release."""

    event = make_event()

    first = ProviderEventRecord(
        data=event,
        version_key="schedule-v1:first",
    )

    second = ProviderEventRecord(
        data=replace(
            event,
            event_key="conflicting-cpi-event",
        ),
        version_key="schedule-v1:second",
    )

    with pytest.raises(EconomicDataConflictError):
        EconomicBatchNormalizationService().normalize(
            make_calendar_batch(
                first,
                second,
            )
        )


def test_reject_conflicting_news_article() -> None:
    """Parehong article key ay hindi dapat may ibang content."""

    article = EconomicNewsArticle(
        headline="Synthetic inflation announcement",
        category=EconomicNewsCategory.INFLATION,
        provenance=make_provenance(),
    )

    first = ProviderNewsRecord(
        data=article,
        article_key="rss:v1:test",
    )

    second = ProviderNewsRecord(
        data=replace(
            article,
            headline="Different synthetic headline",
        ),
        article_key="rss:v1:test",
    )

    batch = EconomicProviderBatch(
        provider_code="bls",
        request=make_request(EconomicProviderCapability.NEWS),
        coverage=ProviderCoverage.PARTIAL,
        articles=(first, second),
        warnings=("Synthetic partial coverage.",),
    )

    with pytest.raises(EconomicDataConflictError):
        EconomicBatchNormalizationService().normalize(batch)
