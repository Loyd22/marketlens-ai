"""Integration tests for refresh units and import attempts."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.economic_context.exceptions import (
    EconomicDataConflictError,
    EconomicRefreshOwnershipError,
    InvalidEconomicContractError,
)
from app.models.economic_context import EconomicSource
from app.repositories.economic_refresh_operation_repository import (
    EconomicRefreshOperationRepository,
)
from app.repositories.economic_refresh_unit_repository import (
    EconomicRefreshUnitRepository,
    ImportOutcomeCounts,
)

START = datetime(2026, 2, 1, tzinfo=UTC)
END = datetime(2026, 2, 11, tzinfo=UTC)


@pytest.fixture
def refresh_context(db_session):
    """Gumawa ng pending operation at active source."""

    operations = EconomicRefreshOperationRepository(db_session)

    units = EconomicRefreshUnitRepository(db_session)

    source = EconomicSource(
        code="test_unit_provider",
        name="Test Unit Provider",
        is_active=True,
    )

    db_session.add(source)
    db_session.flush()

    operation, _ = operations.enqueue(
        requested_start=START,
        requested_end=END,
    )

    return {
        "operations": operations,
        "units": units,
        "source": source,
        "operation": operation,
    }


def add_unit(
    context,
    *,
    capability="calendar",
    max_attempts=3,
):
    """Gumawa ng unit gamit ang synthetic refresh context."""

    return context["units"].add_unit(
        operation_id=context["operation"].id,
        source_id=context["source"].id,
        capability=capability,
        requested_start=START,
        requested_end=END,
        max_attempts=max_attempts,
    )


def claim_operation(context):
    """I-claim ang operation para sa test worker."""

    operation = context["operations"].claim_next(
        worker_id="worker-a",
        lease_seconds=120,
    )

    assert operation is not None

    return operation


def start_attempt(context):
    """Simulan ang susunod na eligible import attempt."""

    result = context["units"].start_next(
        operation_id=context["operation"].id,
        worker_id="worker-a",
        lease_token=context["operation"].lease_token,
    )

    assert result is not None

    return result


def finish(
    context,
    unit,
    attempt,
    *,
    status="completed",
    counts=None,
    failure_code=None,
    retry_delay_seconds=None,
    execution_token=None,
):
    """Tapusin ang synthetic import attempt."""

    return context["units"].finish_attempt(
        operation_id=context["operation"].id,
        unit_id=unit.id,
        attempt_id=attempt.id,
        worker_id="worker-a",
        lease_token=context["operation"].lease_token,
        execution_token=(
            execution_token if execution_token is not None else attempt.execution_token
        ),
        status=status,
        counts=(counts if counts is not None else ImportOutcomeCounts()),
        failure_code=failure_code,
        retry_delay_seconds=retry_delay_seconds,
    )


@pytest.fixture
def running_context(refresh_context):
    """Gumawa ng operation na may running import attempt."""

    add_unit(refresh_context)
    claim_operation(refresh_context)

    unit, attempt = start_attempt(refresh_context)

    return {
        **refresh_context,
        "unit": unit,
        "attempt": attempt,
    }


class TestImportOutcomeCounts:
    """Mga test para sa ingestion counter validation."""

    def test_valid_counters(self):
        """Dapat tanggapin ang consistent record counters."""

        counts = ImportOutcomeCounts(
            received_count=10,
            inserted_count=5,
            duplicate_count=2,
            revision_count=1,
            rejected_count=1,
            conflict_count=1,
        )

        assert counts.received_count == 10
        assert counts.accepted_count == 8

    def test_reject_negative_counter(self):
        """Hindi maaaring negative ang import counters."""

        with pytest.raises(InvalidEconomicContractError):
            ImportOutcomeCounts(received_count=-1)

    def test_reject_inconsistent_counters(self):
        """Dapat katumbas ng received ang classified outcomes."""

        with pytest.raises(InvalidEconomicContractError):
            ImportOutcomeCounts(
                received_count=10,
                inserted_count=5,
            )

    def test_reject_invalid_integer_counter(self):
        """Hindi dapat tumanggap ng boolean o overflow counter."""

        for value in (True, 2_147_483_648):
            with pytest.raises(InvalidEconomicContractError):
                ImportOutcomeCounts(received_count=value)


class TestEconomicRefreshUnitRepository:
    """Mga integration test para sa refresh unit lifecycle."""

    def test_add_unit(
        self,
        refresh_context,
    ):
        """Dapat makagawa ng pending refresh unit."""

        unit, created = add_unit(refresh_context)

        assert created is True
        assert unit.status == "pending"
        assert unit.capability == "calendar"
        assert unit.max_attempts == 3

    def test_duplicate_unit(
        self,
        refresh_context,
    ):
        """Hindi dapat madoble ang parehong refresh unit."""

        first, _ = add_unit(refresh_context)

        duplicate, created = add_unit(refresh_context)

        assert created is False
        assert duplicate.id == first.id

    def test_conflicting_retry_limit(
        self,
        refresh_context,
    ):
        """Dapat tanggihan ang conflicting max attempts."""

        add_unit(
            refresh_context,
            max_attempts=3,
        )

        with pytest.raises(EconomicDataConflictError):
            add_unit(
                refresh_context,
                max_attempts=2,
            )

    def test_separate_capability_units(
        self,
        refresh_context,
    ):
        """Magkaibang units ang magkahiwalay na capabilities."""

        calendar, _ = add_unit(
            refresh_context,
            capability="calendar",
        )

        observations, _ = add_unit(
            refresh_context,
            capability="observations",
        )

        assert calendar.id != observations.id

        units = refresh_context["units"].list_units(refresh_context["operation"].id)

        assert len(units) == 2

    def test_reject_invalid_capability(
        self,
        refresh_context,
    ):
        """Dapat tanggihan ang unsupported capability."""

        with pytest.raises(InvalidEconomicContractError):
            add_unit(
                refresh_context,
                capability="unsupported",
            )

    def test_reject_unit_after_claim(
        self,
        refresh_context,
    ):
        """Hindi dapat baguhin ang plan ng running operation."""

        add_unit(refresh_context)
        claim_operation(refresh_context)

        with pytest.raises(EconomicDataConflictError):
            add_unit(
                refresh_context,
                capability="news",
            )

    def test_start_first_attempt(
        self,
        running_context,
    ):
        """Dapat magsimula ang unit at unang import attempt."""

        unit = running_context["unit"]
        attempt = running_context["attempt"]

        assert unit.status == "running"
        assert unit.next_retry_at is None
        assert attempt.status == "running"
        assert attempt.attempt_number == 1
        assert attempt.execution_token is not None

    def test_reject_second_running_unit(
        self,
        refresh_context,
    ):
        """Isang running unit lamang ang pinapayagan."""

        add_unit(
            refresh_context,
            capability="calendar",
        )

        add_unit(
            refresh_context,
            capability="news",
        )

        claim_operation(refresh_context)
        start_attempt(refresh_context)

        with pytest.raises(EconomicDataConflictError):
            start_attempt(refresh_context)

    def test_complete_attempt(
        self,
        running_context,
    ):
        """Dapat ma-save ang completed attempt at counters."""

        unit, attempt = finish(
            running_context,
            running_context["unit"],
            running_context["attempt"],
            counts=ImportOutcomeCounts(
                received_count=5,
                inserted_count=3,
                duplicate_count=1,
                revision_count=1,
            ),
        )

        assert unit.status == "completed"
        assert attempt.status == "completed"
        assert attempt.received_count == 5
        assert attempt.inserted_count == 3
        assert attempt.duplicate_count == 1
        assert attempt.revision_count == 1
        assert attempt.completed_at is not None
        assert unit.next_retry_at is None

    def test_partial_attempt(
        self,
        running_context,
    ):
        """Dapat ma-record ang partial ingestion outcome."""

        unit, attempt = finish(
            running_context,
            running_context["unit"],
            running_context["attempt"],
            status="partial",
            counts=ImportOutcomeCounts(
                received_count=5,
                inserted_count=3,
                rejected_count=1,
                conflict_count=1,
            ),
        )

        assert unit.status == "partial"
        assert attempt.status == "partial"
        assert attempt.rejected_count == 1
        assert attempt.conflict_count == 1

    def test_permanent_failure(
        self,
        running_context,
    ):
        """Dapat maging terminal ang non-retryable failure."""

        unit, attempt = finish(
            running_context,
            running_context["unit"],
            running_context["attempt"],
            status="failed",
            failure_code="invalid_provider_response",
        )

        assert unit.status == "failed"
        assert attempt.status == "failed"
        assert attempt.failure_code == ("invalid_provider_response")
        assert unit.next_retry_at is None

    def test_schedule_retry(
        self,
        running_context,
    ):
        """Dapat ma-schedule ang pinapayagang retry."""

        unit, attempt = finish(
            running_context,
            running_context["unit"],
            running_context["attempt"],
            status="failed",
            failure_code="provider_timeout",
            retry_delay_seconds=60,
        )

        assert unit.status == "retry_wait"
        assert attempt.status == "failed"
        assert unit.next_retry_at is not None
        assert unit.next_retry_at > attempt.completed_at

    def test_retry_not_claimable_before_due(
        self,
        running_context,
    ):
        """Hindi dapat simulan ang retry bago ang due time."""

        finish(
            running_context,
            running_context["unit"],
            running_context["attempt"],
            status="failed",
            failure_code="provider_timeout",
            retry_delay_seconds=300,
        )

        result = running_context["units"].start_next(
            operation_id=running_context["operation"].id,
            worker_id="worker-a",
            lease_token=(running_context["operation"].lease_token),
        )

        assert result is None

    def test_retry_creates_new_attempt(
        self,
        db_session,
        running_context,
    ):
        """Dapat bagong attempt at token ang bawat retry."""

        first = running_context["attempt"]

        unit, _ = finish(
            running_context,
            running_context["unit"],
            first,
            status="failed",
            failure_code="provider_timeout",
            retry_delay_seconds=60,
        )

        now = db_session.scalar(select(func.clock_timestamp()))

        unit.next_retry_at = now - timedelta(seconds=1)

        db_session.flush()

        retried_unit, second = start_attempt(running_context)

        assert retried_unit.id == unit.id
        assert second.attempt_number == 2
        assert second.id != first.id
        assert second.execution_token != first.execution_token

        attempts = running_context["units"].list_attempts(unit.id)

        assert len(attempts) == 2
        assert attempts[0].status == "failed"
        assert attempts[1].status == "running"

    def test_retry_limit_exhausted(
        self,
        refresh_context,
    ):
        """Hindi dapat mag-retry kapag ubos na ang attempts."""

        add_unit(
            refresh_context,
            max_attempts=1,
        )

        claim_operation(refresh_context)

        unit, attempt = start_attempt(refresh_context)

        unit, attempt = finish(
            refresh_context,
            unit,
            attempt,
            status="failed",
            failure_code="provider_timeout",
            retry_delay_seconds=60,
        )

        assert unit.status == "failed"
        assert unit.next_retry_at is None
        assert attempt.attempt_number == 1

    def test_reject_wrong_execution_token(
        self,
        running_context,
    ):
        """Dapat tanggihan ang maling attempt token."""

        with pytest.raises(EconomicRefreshOwnershipError):
            finish(
                running_context,
                running_context["unit"],
                running_context["attempt"],
                execution_token=uuid4(),
            )

        assert running_context["attempt"].status == "running"

    def test_reject_wrong_operation_token(
        self,
        running_context,
    ):
        """Dapat valid din ang parent operation ownership."""

        with pytest.raises(EconomicRefreshOwnershipError):
            running_context["units"].require_running_attempt(
                operation_id=(running_context["operation"].id),
                unit_id=running_context["unit"].id,
                attempt_id=running_context["attempt"].id,
                worker_id="worker-a",
                lease_token=uuid4(),
                execution_token=(running_context["attempt"].execution_token),
            )

    def test_reject_finished_attempt_reuse(
        self,
        running_context,
    ):
        """Hindi maaaring tapusin muli ang completed attempt."""

        unit = running_context["unit"]
        attempt = running_context["attempt"]

        finish(
            running_context,
            unit,
            attempt,
        )

        with pytest.raises(EconomicRefreshOwnershipError):
            finish(
                running_context,
                unit,
                attempt,
            )

    def test_reject_failure_without_code(
        self,
        running_context,
    ):
        """Dapat may failure code ang failed attempt."""

        with pytest.raises(InvalidEconomicContractError):
            finish(
                running_context,
                running_context["unit"],
                running_context["attempt"],
                status="failed",
            )

    def test_reject_completed_with_rejections(
        self,
        running_context,
    ):
        """Hindi valid ang complete status na may rejected data."""

        with pytest.raises(InvalidEconomicContractError):
            finish(
                running_context,
                running_context["unit"],
                running_context["attempt"],
                counts=ImportOutcomeCounts(
                    received_count=1,
                    rejected_count=1,
                ),
            )

    def test_reject_failed_with_accepted_records(
        self,
        running_context,
    ):
        """Hindi dapat failed ang may committed accepted data."""

        with pytest.raises(InvalidEconomicContractError):
            finish(
                running_context,
                running_context["unit"],
                running_context["attempt"],
                status="failed",
                failure_code="provider_timeout",
                counts=ImportOutcomeCounts(
                    received_count=1,
                    inserted_count=1,
                ),
            )
