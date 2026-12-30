"""Integration tests para sa batch persistence at outcome accounting."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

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
    EconomicValueType,
)
from app.economic_context.exceptions import (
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
from app.repositories.economic_refresh_lifecycle_repository import (
    EconomicRefreshLifecycleRepository,
)
from app.repositories.economic_refresh_operation_repository import (
    EconomicRefreshOperationRepository,
)
from app.repositories.economic_refresh_unit_repository import (
    EconomicRefreshUnitRepository,
)
from app.repositories.economic_source_repository import (
    EconomicSourceRepository,
)
from app.services.economic_batch_persistence_service import (
    EconomicBatchPersistenceService,
)
from app.services.economic_import_persistence_service import (
    EconomicExecutionContext,
)

START = datetime(2026, 3, 1, tzinfo=UTC)

END = datetime(2026, 3, 20, tzinfo=UTC)

PROVIDER_CODE = "test_batch_provider"

EVENT_KEY = "test-batch-fed-rate-decision"


def make_provenance() -> EconomicProvenance:
    """Gumawa ng synthetic economic source provenance."""

    return EconomicProvenance(
        provider_code=PROVIDER_CODE,
        publisher="Synthetic Test Publisher",
        retrieved_at=END,
        source_url="https://example.com/economic",
    )


def make_event() -> EconomicEvent:
    """Gumawa ng synthetic Federal Reserve event."""

    return EconomicEvent(
        event_key=EVENT_KEY,
        event_type=EconomicEventType.FED_RATE_DECISION,
        country=EconomicCountry.US,
        title="Synthetic Rate Decision",
        status=EconomicEventStatus.RELEASED,
        provenance=make_provenance(),
    )


def make_observation(
    value: str = "4.00",
) -> EconomicObservation:
    """Gumawa ng synthetic interest rate observation."""

    return EconomicObservation(
        event_key=EVENT_KEY,
        indicator=EconomicIndicator.FED_RATE_LOWER,
        value_type=EconomicValueType.ACTUAL,
        value=Decimal(value),
        reference_period=None,
        provenance=make_provenance(),
    )


def make_request(
    capability: EconomicProviderCapability,
) -> EconomicProviderRequest:
    """Gumawa ng matching economic provider request."""

    return EconomicProviderRequest(
        capability=capability,
        requested_start=START,
        requested_end=END,
    )


def create_execution(
    db_session: Session,
    capability: EconomicProviderCapability,
) -> EconomicExecutionContext:
    """Gumawa ng valid owned operation at running attempt."""

    sources = EconomicSourceRepository(db_session)

    operations = EconomicRefreshOperationRepository(db_session)

    units = EconomicRefreshUnitRepository(db_session)

    source, _ = sources.register(
        code=PROVIDER_CODE,
        name="Synthetic Test Publisher",
    )

    sources.set_active(
        source_id=source.id,
        is_active=True,
    )

    operation, _ = operations.enqueue(
        requested_start=START,
        requested_end=END,
    )

    units.add_unit(
        operation_id=operation.id,
        source_id=source.id,
        capability=capability.value,
        requested_start=START,
        requested_end=END,
    )

    claimed = operations.claim_next(
        worker_id="batch-test-worker",
        lease_seconds=120,
    )

    assert claimed is not None
    assert claimed.lease_token is not None

    started = units.start_next(
        operation_id=claimed.id,
        worker_id="batch-test-worker",
        lease_token=claimed.lease_token,
    )

    assert started is not None

    unit, attempt = started

    return EconomicExecutionContext(
        operation_id=claimed.id,
        unit_id=unit.id,
        attempt_id=attempt.id,
        worker_id="batch-test-worker",
        lease_token=claimed.lease_token,
        execution_token=attempt.execution_token,
    )


def test_persist_event_and_observation(
    db_session: Session,
) -> None:
    """Dapat ma-save ang event bago ang dependent observation."""

    capability = EconomicProviderCapability.OBSERVATIONS

    context = create_execution(
        db_session,
        capability,
    )

    batch = EconomicProviderBatch(
        provider_code=PROVIDER_CODE,
        request=make_request(capability),
        coverage=ProviderCoverage.COMPLETE,
        events=(
            ProviderEventRecord(
                data=make_event(),
                version_key="event-v1",
            ),
        ),
        observations=(
            ProviderObservationRecord(
                data=make_observation(),
                version_key="observation-v1",
            ),
        ),
    )

    service = EconomicBatchPersistenceService(db_session)

    unit, attempt = service.persist(
        context=context,
        batch=batch,
    )

    assert unit.status == "completed"
    assert attempt.status == "completed"

    assert attempt.received_count == 2
    assert attempt.inserted_count == 2
    assert attempt.duplicate_count == 0
    assert attempt.revision_count == 0


def test_classify_duplicates_and_revisions(
    db_session: Session,
) -> None:
    """Tamang bilang ng original, duplicate at revised records."""

    capability = EconomicProviderCapability.OBSERVATIONS

    context = create_execution(
        db_session,
        capability,
    )

    original = ProviderObservationRecord(
        data=make_observation(),
        version_key="observation-v1",
    )

    revised = ProviderObservationRecord(
        data=make_observation("4.25"),
        version_key="observation-v2",
    )

    batch = EconomicProviderBatch(
        provider_code=PROVIDER_CODE,
        request=make_request(capability),
        coverage=ProviderCoverage.COMPLETE,
        events=(
            ProviderEventRecord(
                data=make_event(),
                version_key="event-v1",
            ),
        ),
        observations=(
            original,
            original,
            revised,
        ),
    )

    _, attempt = EconomicBatchPersistenceService(db_session).persist(
        context=context,
        batch=batch,
    )

    assert attempt.status == "completed"
    assert attempt.received_count == 4
    assert attempt.inserted_count == 2
    assert attempt.duplicate_count == 1
    assert attempt.revision_count == 1


def test_classify_event_revision(
    db_session: Session,
) -> None:
    """Dapat ma-classify ang bagong event version bilang revision."""

    capability = EconomicProviderCapability.CALENDAR

    context = create_execution(
        db_session,
        capability,
    )

    event = make_event()

    batch = EconomicProviderBatch(
        provider_code=PROVIDER_CODE,
        request=make_request(capability),
        coverage=ProviderCoverage.COMPLETE,
        events=(
            ProviderEventRecord(
                data=event,
                version_key="event-v1",
            ),
            ProviderEventRecord(
                data=replace(
                    event,
                    title="Updated Synthetic Rate Decision",
                ),
                version_key="event-v2",
            ),
        ),
    )

    _, attempt = EconomicBatchPersistenceService(db_session).persist(
        context=context,
        batch=batch,
    )

    assert attempt.received_count == 2
    assert attempt.inserted_count == 1
    assert attempt.revision_count == 1


def test_partial_news_coverage(
    db_session: Session,
) -> None:
    """Partial ang valid news retrieval na incomplete ang coverage."""

    capability = EconomicProviderCapability.NEWS

    context = create_execution(
        db_session,
        capability,
    )

    article = EconomicNewsArticle(
        headline="Synthetic Monetary Announcement",
        category=EconomicNewsCategory.MONETARY_POLICY,
        provenance=make_provenance(),
    )

    batch = EconomicProviderBatch(
        provider_code=PROVIDER_CODE,
        request=make_request(capability),
        coverage=ProviderCoverage.PARTIAL,
        articles=(
            ProviderNewsRecord(
                data=article,
                article_key="news-v1",
            ),
        ),
        warnings=("Limited RSS coverage.",),
    )

    unit, attempt = EconomicBatchPersistenceService(db_session).persist(
        context=context,
        batch=batch,
    )

    assert unit.status == "partial"
    assert attempt.status == "partial"
    assert attempt.inserted_count == 1
    assert attempt.failure_code == "partial_coverage"


def test_provider_rejections_are_counted(
    db_session: Session,
) -> None:
    """Kasama sa received count ang rejected provider candidates."""

    capability = EconomicProviderCapability.CALENDAR

    context = create_execution(
        db_session,
        capability,
    )

    batch = EconomicProviderBatch(
        provider_code=PROVIDER_CODE,
        request=make_request(capability),
        coverage=ProviderCoverage.PARTIAL,
        events=(
            ProviderEventRecord(
                data=make_event(),
                version_key="event-v1",
            ),
        ),
        rejected_count=2,
        warnings=("Synthetic rejected records.",),
    )

    _, attempt = EconomicBatchPersistenceService(db_session).persist(
        context=context,
        batch=batch,
    )

    assert attempt.status == "partial"
    assert attempt.received_count == 3
    assert attempt.inserted_count == 1
    assert attempt.rejected_count == 2


def test_empty_partial_batch_fails(
    db_session: Session,
) -> None:
    """Hindi valid ang partial outcome na walang accepted records."""

    capability = EconomicProviderCapability.NEWS

    context = create_execution(
        db_session,
        capability,
    )

    batch = EconomicProviderBatch(
        provider_code=PROVIDER_CODE,
        request=make_request(capability),
        coverage=ProviderCoverage.PARTIAL,
        warnings=("No available news records.",),
    )

    unit, attempt = EconomicBatchPersistenceService(db_session).persist(
        context=context,
        batch=batch,
    )

    assert unit.status == "failed"
    assert attempt.status == "failed"
    assert attempt.failure_code == "no_accepted_records"


def test_missing_event_rejects_observation(
    db_session: Session,
) -> None:
    """Hindi dapat ma-save ang observation na walang event identity."""

    capability = EconomicProviderCapability.OBSERVATIONS

    context = create_execution(
        db_session,
        capability,
    )

    observation = replace(
        make_observation(),
        event_key="missing-test-event",
    )

    batch = EconomicProviderBatch(
        provider_code=PROVIDER_CODE,
        request=make_request(capability),
        coverage=ProviderCoverage.COMPLETE,
        observations=(
            ProviderObservationRecord(
                data=observation,
                version_key="missing-event-v1",
            ),
        ),
    )

    _, attempt = EconomicBatchPersistenceService(db_session).persist(
        context=context,
        batch=batch,
    )

    assert attempt.status == "failed"
    assert attempt.received_count == 1
    assert attempt.rejected_count == 1
    assert attempt.inserted_count == 0


def test_conflicting_stored_version_is_counted(
    db_session: Session,
) -> None:
    """I-count ang conflict sa previously stored immutable version."""

    capability = EconomicProviderCapability.CALENDAR

    first_context = create_execution(
        db_session,
        capability,
    )

    event = make_event()

    first_batch = EconomicProviderBatch(
        provider_code=PROVIDER_CODE,
        request=make_request(capability),
        coverage=ProviderCoverage.COMPLETE,
        events=(
            ProviderEventRecord(
                data=event,
                version_key="event-v1",
            ),
        ),
    )

    service = EconomicBatchPersistenceService(db_session)

    service.persist(
        context=first_context,
        batch=first_batch,
    )

    lifecycle = EconomicRefreshLifecycleRepository(db_session)

    lifecycle.settle_owned(
        operation_id=first_context.operation_id,
        worker_id=first_context.worker_id,
        lease_token=first_context.lease_token,
    )

    second_context = create_execution(
        db_session,
        capability,
    )

    second_batch = replace(
        first_batch,
        events=(
            ProviderEventRecord(
                data=replace(
                    event,
                    title="Conflicting Synthetic Title",
                ),
                version_key="event-v1",
            ),
        ),
    )

    _, attempt = service.persist(
        context=second_context,
        batch=second_batch,
    )

    assert attempt.status == "failed"
    assert attempt.received_count == 1
    assert attempt.conflict_count == 1
    assert attempt.inserted_count == 0


def test_mismatched_batch_range_is_rejected(
    db_session: Session,
) -> None:
    """Hindi dapat i-persist ang batch mula sa ibang request."""

    capability = EconomicProviderCapability.CALENDAR

    context = create_execution(
        db_session,
        capability,
    )

    batch = EconomicProviderBatch(
        provider_code=PROVIDER_CODE,
        request=EconomicProviderRequest(
            capability=capability,
            requested_start=START,
            requested_end=END + timedelta(days=1),
        ),
        coverage=ProviderCoverage.COMPLETE,
    )

    with pytest.raises(InvalidEconomicContractError):
        EconomicBatchPersistenceService(db_session).persist(
            context=context,
            batch=batch,
        )

    attempt = EconomicRefreshUnitRepository(db_session).get_attempt(context.attempt_id)

    assert attempt is not None
    assert attempt.status == "running"
