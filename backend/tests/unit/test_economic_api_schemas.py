"""Unit tests for economic context API schemas."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.schemas.economic_context_query import (
    EconomicEventsQuery,
    EconomicNewsQuery,
    EconomicObservationGroupResponse,
    EconomicObservationVersionResponse,
    EconomicProvenanceResponse,
    EconomicSourceResponse,
    EconomicTimestampResponse,
)
from app.schemas.economic_refresh import (
    EconomicImportCountsResponse,
    EconomicRefreshProgressResponse,
    EconomicRefreshRequest,
)

NOW = datetime(
    2026,
    12,
    30,
    5,
    0,
    tzinfo=UTC,
)


def make_provenance() -> EconomicProvenanceResponse:
    """Gumawa ng synthetic economic provenance."""

    return EconomicProvenanceResponse(
        provider_code="federal_reserve",
        publisher="Test Publisher",
        published=EconomicTimestampResponse(
            precision="unknown",
        ),
        retrieved_at=NOW,
        import_attempt_id=1,
        content_hash="a" * 64,
    )


def test_valid_event_query() -> None:
    """Tumatanggap ng valid economic calendar query."""

    query = EconomicEventsQuery(
        start_date="2026-01-01",
        end_date="2026-02-01",
        event_type="fed_rate_decision",
        provider_code="federal_reserve",
    )

    assert query.limit == 50

    assert query.offset == 0

    assert query.event_type.value == "fed_rate_decision"


@pytest.mark.parametrize(
    "overrides",
    [
        {
            "start_date": "2026-02-01",
            "end_date": "2026-01-01",
        },
        {
            "start_date": "2026-01-01",
            "end_date": "2026-01-01",
        },
        {
            "end_date": "2028-01-01",
        },
        {
            "start_date": "2026-01-01T00:00:00Z",
        },
        {
            "limit": 101,
        },
        {
            "limit": 0,
        },
        {
            "limit": True,
        },
        {
            "limit": 10.5,
        },
        {
            "offset": -1,
        },
        {
            "offset": 10_001,
        },
        {
            "event_type": "unknown_event",
        },
        {
            "provider_code": "Invalid Provider",
        },
        {
            "unexpected_field": "invalid",
        },
    ],
)
def test_invalid_event_query(overrides) -> None:
    """Tanggihan ang invalid at oversized queries."""

    data = {
        "start_date": "2026-01-01",
        "end_date": "2026-02-01",
    }

    data.update(overrides)

    with pytest.raises(ValidationError):
        EconomicEventsQuery(**data)


def test_query_string_pagination() -> None:
    """Tanggapin ang numerical query string values."""

    query = EconomicEventsQuery(
        start_date="2026-01-01",
        end_date="2026-02-01",
        limit="25",
        offset="50",
    )

    assert query.limit == 25

    assert query.offset == 50


def test_eastern_daylight_saving_boundary() -> None:
    """Tamang UTC conversion kahit daylight saving transition."""

    query = EconomicEventsQuery(
        start_date="2026-03-08",
        end_date="2026-03-09",
    )

    start, end = query.to_utc_bounds()

    assert start == datetime(2026, 3, 8, 5, tzinfo=UTC)

    assert end == datetime(2026, 3, 9, 4, tzinfo=UTC)

    assert end - start == timedelta(hours=23)


def test_valid_news_query() -> None:
    """Tanggapin ang supported economic news category."""

    query = EconomicNewsQuery(
        start_date="2026-01-01",
        end_date="2026-01-10",
        category="monetary_policy",
    )

    assert query.category.value == "monetary_policy"


def test_date_only_timestamp() -> None:
    """Panatilihin ang date-only source timestamp."""

    result = EconomicTimestampResponse(
        date="2026-12-10",
        precision="date_only",
    )

    payload = result.model_dump(mode="json")

    assert payload["at"] is None

    assert payload["date"] == "2026-12-10"


def test_unknown_timestamp() -> None:
    """Huwag mag-imbento ng missing timestamp."""

    result = EconomicTimestampResponse(
        precision="unknown",
    )

    assert result.at is None

    assert result.date is None


@pytest.mark.parametrize(
    "data",
    [
        {
            "precision": "unknown",
            "at": NOW,
        },
        {
            "precision": "date_only",
            "at": NOW,
        },
        {
            "precision": "date_only",
        },
        {
            "precision": "minute",
            "at": NOW.replace(second=20),
        },
        {
            "precision": "second",
            "at": NOW.replace(microsecond=100),
        },
        {
            "precision": "second",
            "at": NOW.replace(tzinfo=None),
        },
    ],
)
def test_invalid_timestamp_precision(data) -> None:
    """Tanggihan ang inconsistent timestamp precision."""

    with pytest.raises(ValidationError):
        EconomicTimestampResponse(**data)


def test_decimal_precision_and_missing_values() -> None:
    """I-preserve ang exact value at unavailable forecast."""

    observation = EconomicObservationVersionResponse(
        observation_id=1,
        version_id=1,
        event_id=1,
        version_key="synthetic-version",
        indicator="fed_rate_upper",
        value_type="actual",
        value=Decimal("4.25000000"),
        unit="percent",
        provenance=make_provenance(),
    )

    group = EconomicObservationGroupResponse(
        event_id=1,
        provider_code="federal_reserve",
        indicator="fed_rate_upper",
        unit="percent",
        actual=observation,
    )

    payload = group.model_dump(mode="json")

    assert payload["actual"]["value"] == "4.25000000"

    assert payload["forecast"] is None

    assert payload["previous"] is None


def test_negative_observation_value_is_preserved() -> None:
    """Tanggapin ang valid negative economic observations."""

    observation = EconomicObservationVersionResponse(
        observation_id=1,
        version_id=1,
        event_id=1,
        version_key="synthetic-version",
        indicator="nfp_change",
        value_type="actual",
        value=Decimal("-25000"),
        unit="jobs",
        provenance=make_provenance(),
    )

    assert observation.model_dump(mode="json")["value"] == "-25000"


def test_observation_group_rejects_wrong_value_type() -> None:
    """Pigilan ang actual value na mapunta sa forecast slot."""

    observation = EconomicObservationVersionResponse(
        observation_id=1,
        version_id=1,
        event_id=1,
        version_key="synthetic-version",
        indicator="fed_rate_upper",
        value_type="actual",
        value=Decimal("4.25"),
        unit="percent",
        provenance=make_provenance(),
    )

    with pytest.raises(ValidationError):
        EconomicObservationGroupResponse(
            event_id=1,
            provider_code="federal_reserve",
            indicator="fed_rate_upper",
            unit="percent",
            forecast=observation,
        )


def test_disabled_provider_availability() -> None:
    """Hindi available ang disabled provider."""

    source = EconomicSourceResponse(
        provider_code="bls",
        name="Test Provider",
        configured=False,
        registered=True,
        database_active=False,
        available=False,
        capabilities=[],
        freshness=[],
    )

    assert source.available is False


def test_inconsistent_provider_availability() -> None:
    """Tanggihan ang maling available provider state."""

    with pytest.raises(ValidationError):
        EconomicSourceResponse(
            provider_code="bls",
            name="Test Provider",
            configured=False,
            registered=True,
            database_active=False,
            available=True,
            capabilities=[],
            freshness=[],
        )


def test_valid_future_refresh_range() -> None:
    """Payagan ang future calendar refresh range."""

    request = EconomicRefreshRequest(
        requested_start=NOW,
        requested_end=NOW + timedelta(days=30),
    )

    assert request.requested_end > request.requested_start


@pytest.mark.parametrize(
    "data",
    [
        {
            "requested_start": NOW,
            "requested_end": NOW,
        },
        {
            "requested_start": NOW,
            "requested_end": NOW - timedelta(days=1),
        },
        {
            "requested_start": NOW,
            "requested_end": NOW + timedelta(days=367),
        },
        {
            "requested_start": NOW.replace(tzinfo=None),
            "requested_end": NOW,
        },
        {
            "requested_start": 1_800_000_000,
            "requested_end": NOW,
        },
    ],
)
def test_invalid_refresh_request(data) -> None:
    """Tanggihan ang invalid refresh intervals."""

    with pytest.raises(ValidationError):
        EconomicRefreshRequest(**data)


def test_refresh_timestamp_normalization() -> None:
    """I-normalize ang timezone-aware input sa UTC."""

    request = EconomicRefreshRequest(
        requested_start="2026-12-01T08:00:00+08:00",
        requested_end="2026-12-02T08:00:00+08:00",
    )

    assert request.requested_start == datetime(2026, 12, 1, tzinfo=UTC)

    assert request.model_dump(mode="json")["requested_start"] == "2026-12-01T00:00:00Z"


def test_import_accounting() -> None:
    """Tiyaking correct ang classified import counts."""

    counts = EconomicImportCountsResponse(
        received_count=20,
        inserted_count=16,
        duplicate_count=0,
        revision_count=4,
        rejected_count=0,
        conflict_count=0,
    )

    assert counts.persisted_count == 20


def test_invalid_import_accounting() -> None:
    """Tanggihan ang inconsistent record counters."""

    with pytest.raises(ValidationError):
        EconomicImportCountsResponse(
            received_count=20,
            inserted_count=10,
            duplicate_count=0,
            revision_count=4,
            rejected_count=0,
            conflict_count=0,
        )


def test_partial_operation_can_finish_all_units() -> None:
    """Maaaring 100 percent ang execution pero partial coverage."""

    progress = EconomicRefreshProgressResponse(
        total=3,
        pending=0,
        running=0,
        retry_wait=0,
        completed=2,
        partial=1,
        failed=0,
    )

    assert progress.finished == 3

    assert progress.remaining == 0

    assert progress.progress_percentage == 100.0


def test_invalid_progress_counts() -> None:
    """Tanggihan ang inconsistent refresh unit totals."""

    with pytest.raises(ValidationError):
        EconomicRefreshProgressResponse(
            total=3,
            pending=0,
            running=0,
            retry_wait=0,
            completed=1,
            partial=0,
            failed=0,
        )
