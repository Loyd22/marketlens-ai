"""Integration tests for economic version repositories."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.economic_context.contracts import (
    EconomicCountry,
    EconomicEventStatus,
    EconomicEventType,
    EconomicIndicator,
    EconomicProvenance,
    EconomicTimestamp,
    EconomicValueType,
    TimestampPrecision,
)
from app.economic_context.contracts import (
    EconomicEvent as EconomicEventContract,
)
from app.economic_context.contracts import (
    EconomicObservation as EconomicObservationContract,
)
from app.economic_context.exceptions import (
    EconomicDataConflictError,
    InvalidEconomicContractError,
)
from app.models.economic_context import (
    EconomicEvent,
    EconomicSource,
)
from app.models.economic_refresh import (
    EconomicImportAttempt,
    EconomicRefreshOperation,
    EconomicRefreshUnit,
)
from app.repositories.economic_event_version_repository import (
    EconomicEventVersionRepository,
)
from app.repositories.economic_observation_repository import (
    EconomicObservationRepository,
)
from app.repositories.economic_persistence_utils import (
    validate_numeric_value,
)

NOW = datetime(2026, 2, 11, 14, 0, tzinfo=UTC)
REFERENCE_PERIOD = date(2026, 1, 1)


@pytest.fixture
def economic_context(db_session: Session):
    """Gumawa ng test source, event at import attempts."""

    source = EconomicSource(
        code="test_economic_provider",
        name="Test Economic Provider",
        is_active=True,
    )

    event = EconomicEvent(
        event_key="test-us-cpi-2026-01",
        event_type="cpi_release",
        country="US",
        reference_period=REFERENCE_PERIOD,
    )

    operation = EconomicRefreshOperation(
        status="running",
        requested_start=NOW - timedelta(days=30),
        requested_end=NOW,
        worker_id="test-worker",
        lease_token=uuid4(),
        lease_expires_at=NOW + timedelta(minutes=10),
        started_at=NOW,
    )

    db_session.add_all([source, event, operation])
    db_session.flush()

    attempts = {}

    for capability in ("calendar", "observations"):
        unit = EconomicRefreshUnit(
            operation_id=operation.id,
            source_id=source.id,
            capability=capability,
            requested_start=NOW - timedelta(days=30),
            requested_end=NOW,
            status="running",
            max_attempts=3,
        )

        db_session.add(unit)
        db_session.flush()

        attempt = EconomicImportAttempt(
            unit_id=unit.id,
            attempt_number=1,
            execution_token=uuid4(),
            status="running",
            started_at=NOW,
        )

        db_session.add(attempt)
        db_session.flush()

        attempts[capability] = attempt

    return {
        "source": source,
        "event": event,
        "calendar_attempt": attempts["calendar"],
        "observation_attempt": attempts["observations"],
    }


def make_provenance() -> EconomicProvenance:
    """Gumawa ng synthetic source provenance."""

    return EconomicProvenance(
        provider_code="test_economic_provider",
        publisher="Test Publisher",
        retrieved_at=NOW,
        source_url="https://example.com/economic-release",
        published_at=EconomicTimestamp(
            value=NOW - timedelta(minutes=30),
            precision=TimestampPrecision.MINUTE,
        ),
    )


def make_event() -> EconomicEventContract:
    """Gumawa ng synthetic CPI event contract."""

    return EconomicEventContract(
        event_key="test-us-cpi-2026-01",
        event_type=EconomicEventType.CPI_RELEASE,
        country=EconomicCountry.US,
        title="US CPI Release",
        status=EconomicEventStatus.RELEASED,
        reference_period=REFERENCE_PERIOD,
        scheduled_at=EconomicTimestamp(
            value=NOW - timedelta(minutes=30),
            precision=TimestampPrecision.MINUTE,
        ),
        released_at=EconomicTimestamp(
            value=NOW - timedelta(minutes=30),
            precision=TimestampPrecision.MINUTE,
        ),
        provenance=make_provenance(),
    )


def make_observation(
    value: str = "0.3",
) -> EconomicObservationContract:
    """Gumawa ng synthetic CPI observation contract."""

    return EconomicObservationContract(
        event_key="test-us-cpi-2026-01",
        indicator=EconomicIndicator.CPI_MOM,
        value_type=EconomicValueType.ACTUAL,
        value=Decimal(value),
        reference_period=REFERENCE_PERIOD,
        provenance=make_provenance(),
    )


def append_event(
    repository,
    context,
    *,
    version_key="v1",
    event=None,
):
    """Mag-save ng event version gamit ang test fixture."""

    return repository.append_version(
        event_id=context["event"].id,
        source_id=context["source"].id,
        import_attempt_id=context["calendar_attempt"].id,
        version_key=version_key,
        event=event if event is not None else make_event(),
    )


def append_observation(
    repository,
    context,
    *,
    version_key="v1",
    observation=None,
):
    """Mag-save ng observation gamit ang test fixture."""

    return repository.append_version(
        event_id=context["event"].id,
        source_id=context["source"].id,
        import_attempt_id=context["observation_attempt"].id,
        version_key=version_key,
        observation=(observation if observation is not None else make_observation()),
    )


class TestEconomicEventVersionRepository:
    """Mga integration test para sa economic event versions."""

    def test_insert_event_version(
        self,
        db_session,
        economic_context,
    ):
        """Dapat ma-save ang unang event version."""

        repository = EconomicEventVersionRepository(db_session)

        version, created = append_event(
            repository,
            economic_context,
        )

        assert created is True
        assert version.title == "US CPI Release"
        assert version.version_key == "v1"
        assert len(version.content_hash) == 64

    def test_duplicate_ignores_retrieval_time(
        self,
        db_session,
        economic_context,
    ):
        """Hindi dapat maging revision ang muling pag-download."""

        repository = EconomicEventVersionRepository(db_session)

        first, _ = append_event(
            repository,
            economic_context,
        )

        event = make_event()

        later = replace(
            event,
            provenance=replace(
                event.provenance,
                retrieved_at=NOW + timedelta(hours=1),
            ),
        )

        duplicate, created = append_event(
            repository,
            economic_context,
            event=later,
        )

        assert created is False
        assert duplicate.id == first.id
        assert duplicate.retrieved_at == NOW

    def test_conflicting_event_version(
        self,
        db_session,
        economic_context,
    ):
        """Dapat tanggihan ang parehong key na ibang content."""

        repository = EconomicEventVersionRepository(db_session)

        first, _ = append_event(
            repository,
            economic_context,
        )

        changed = replace(
            make_event(),
            title="Changed CPI Release",
        )

        with pytest.raises(EconomicDataConflictError):
            append_event(
                repository,
                economic_context,
                event=changed,
            )

        assert first.title == "US CPI Release"

    def test_preserve_distinct_event_version(
        self,
        db_session,
        economic_context,
    ):
        """Dapat mapanatili ang magkahiwalay na versions."""

        repository = EconomicEventVersionRepository(db_session)

        first, _ = append_event(
            repository,
            economic_context,
        )

        changed = replace(
            make_event(),
            title="Updated CPI Release",
        )

        second, created = append_event(
            repository,
            economic_context,
            version_key="v2",
            event=changed,
        )

        assert created is True
        assert first.id != second.id
        assert first.title == "US CPI Release"

        versions = repository.list_versions(economic_context["event"].id)

        assert len(versions) == 2

    def test_reject_mismatched_provider(
        self,
        db_session,
        economic_context,
    ):
        """Dapat tanggihan ang maling provider code."""

        repository = EconomicEventVersionRepository(db_session)

        event = make_event()

        invalid = replace(
            event,
            provenance=replace(
                event.provenance,
                provider_code="other_provider",
            ),
        )

        with pytest.raises(InvalidEconomicContractError):
            append_event(
                repository,
                economic_context,
                event=invalid,
            )


class TestEconomicObservationRepository:
    """Mga integration test para sa economic observations."""

    def test_insert_observation_version(
        self,
        db_session,
        economic_context,
    ):
        """Dapat ma-save ang unang observation version."""

        repository = EconomicObservationRepository(db_session)

        version, created = append_observation(
            repository,
            economic_context,
        )

        assert created is True
        assert version.value == Decimal("0.3")

        identity = repository.get_by_id(version.observation_id)

        assert identity is not None
        assert identity.indicator == "cpi_mom"
        assert identity.value_type == "actual"

    def test_duplicate_observation(
        self,
        db_session,
        economic_context,
    ):
        """Dapat isang version lamang ang duplicate value."""

        repository = EconomicObservationRepository(db_session)

        first, _ = append_observation(
            repository,
            economic_context,
        )

        duplicate, created = append_observation(
            repository,
            economic_context,
            observation=make_observation("0.3000"),
        )

        assert created is False
        assert duplicate.id == first.id

    def test_preserve_revision(
        self,
        db_session,
        economic_context,
    ):
        """Dapat mapanatili ang original at revised values."""

        repository = EconomicObservationRepository(db_session)

        first, _ = append_observation(
            repository,
            economic_context,
        )

        revised, created = append_observation(
            repository,
            economic_context,
            version_key="v2",
            observation=make_observation("0.4"),
        )

        assert created is True
        assert revised.id != first.id

        assert revised.observation_id == first.observation_id

        assert first.value == Decimal("0.3")
        assert revised.value == Decimal("0.4")

        versions = repository.list_versions(first.observation_id)

        assert len(versions) == 2

    def test_same_value_different_versions(
        self,
        db_session,
        economic_context,
    ):
        """Dapat mapanatili ang distinct release identities."""

        repository = EconomicObservationRepository(db_session)

        first, _ = append_observation(
            repository,
            economic_context,
        )

        second, created = append_observation(
            repository,
            economic_context,
            version_key="v2",
        )

        assert created is True
        assert first.id != second.id

    def test_conflicting_observation_version(
        self,
        db_session,
        economic_context,
    ):
        """Dapat tanggihan ang conflicting version key."""

        repository = EconomicObservationRepository(db_session)

        first, _ = append_observation(
            repository,
            economic_context,
        )

        with pytest.raises(EconomicDataConflictError):
            append_observation(
                repository,
                economic_context,
                observation=make_observation("0.8"),
            )

        assert first.value == Decimal("0.3")

    def test_separate_value_types(
        self,
        db_session,
        economic_context,
    ):
        """Magkaibang identity ang actual at forecast."""

        repository = EconomicObservationRepository(db_session)

        actual, _ = append_observation(
            repository,
            economic_context,
        )

        forecast, _ = append_observation(
            repository,
            economic_context,
            observation=replace(
                make_observation(),
                value_type=EconomicValueType.FORECAST,
            ),
        )

        assert actual.observation_id != forecast.observation_id

    def test_previous_value_reference_period(
        self,
        db_session,
        economic_context,
    ):
        """Dapat mapanatili ang period ng previous value."""

        repository = EconomicObservationRepository(db_session)

        previous, created = append_observation(
            repository,
            economic_context,
            observation=replace(
                make_observation(),
                value_type=EconomicValueType.PREVIOUS,
                reference_period=date(2025, 12, 1),
            ),
        )

        assert created is True

        identity = repository.get_by_id(previous.observation_id)

        assert identity is not None
        assert identity.reference_period == date(2025, 12, 1)

    def test_reject_invalid_monthly_period(
        self,
        db_session,
        economic_context,
    ):
        """Dapat tanggihan ang hindi tugmang reference period."""

        repository = EconomicObservationRepository(db_session)

        observation = replace(
            make_observation(),
            reference_period=date(2025, 12, 1),
        )

        with pytest.raises(InvalidEconomicContractError):
            append_observation(
                repository,
                economic_context,
                observation=observation,
            )

    def test_reject_invalid_indicator(
        self,
        db_session,
        economic_context,
    ):
        """Hindi maaaring NFP indicator ang CPI event."""

        repository = EconomicObservationRepository(db_session)

        observation = replace(
            make_observation("100000"),
            indicator=EconomicIndicator.NFP_CHANGE,
        )

        with pytest.raises(InvalidEconomicContractError):
            append_observation(
                repository,
                economic_context,
                observation=observation,
            )

    def test_reject_calendar_import_attempt(
        self,
        db_session,
        economic_context,
    ):
        """Hindi dapat observations ang calendar capability."""

        repository = EconomicObservationRepository(db_session)

        with pytest.raises(InvalidEconomicContractError):
            repository.append_version(
                event_id=economic_context["event"].id,
                source_id=economic_context["source"].id,
                import_attempt_id=(economic_context["calendar_attempt"].id),
                version_key="v1",
                observation=make_observation(),
            )

    def test_reject_excess_precision(
        self,
        db_session,
        economic_context,
    ):
        """Hindi dapat i-round nang tahimik ang economic value."""

        repository = EconomicObservationRepository(db_session)

        with pytest.raises(InvalidEconomicContractError):
            append_observation(
                repository,
                economic_context,
                observation=make_observation("0.123456789"),
            )


@pytest.mark.parametrize(
    "value",
    [
        "NaN",
        "Infinity",
        "-Infinity",
        "10000000000000000",
        "-10000000000000000",
        "0.000000001",
    ],
)
def test_reject_unrepresentable_numeric_values(value):
    """Dapat tanggihan ang invalid database numeric values."""

    with pytest.raises(InvalidEconomicContractError):
        validate_numeric_value(Decimal(value))
