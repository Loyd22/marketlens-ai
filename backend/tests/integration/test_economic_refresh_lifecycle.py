"""Integration tests for recovery and fenced persistence."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.economic_context.contracts import (
    EconomicNewsArticle as EconomicNewsArticleContract,
)
from app.economic_context.contracts import (
    EconomicNewsCategory,
    EconomicProvenance,
    EconomicTimestamp,
    TimestampPrecision,
)
from app.economic_context.exceptions import (
    EconomicDataConflictError,
    EconomicRefreshOwnershipError,
    InvalidEconomicContractError,
)
from app.models.economic_context import EconomicSource
from app.repositories.economic_news_repository import (
    EconomicNewsRepository,
)
from app.repositories.economic_refresh_lifecycle_repository import (
    EconomicRefreshLifecycleRepository,
)
from app.repositories.economic_refresh_operation_repository import (
    EconomicRefreshOperationRepository,
)
from app.repositories.economic_refresh_unit_repository import (
    EconomicRefreshUnitRepository,
    ImportOutcomeCounts,
)
from app.services.economic_import_persistence_service import (
    EconomicExecutionContext,
    EconomicImportPersistenceService,
)

START = datetime(2026, 2, 1, tzinfo=UTC)
END = datetime(2026, 2, 11, tzinfo=UTC)


@pytest.fixture
def lifecycle_context(db_session):
    """Gumawa ng repositories, source at pending operation."""

    operations = EconomicRefreshOperationRepository(db_session)

    units = EconomicRefreshUnitRepository(db_session)

    lifecycle = EconomicRefreshLifecycleRepository(db_session)

    source = EconomicSource(
        code="test_lifecycle_provider",
        name="Test Lifecycle Provider",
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
        "lifecycle": lifecycle,
        "source": source,
        "operation": operation,
    }


def add_unit(
    context,
    *,
    capability="news",
    max_attempts=3,
):
    """Magdagdag ng synthetic refresh unit."""

    unit, _ = context["units"].add_unit(
        operation_id=context["operation"].id,
        source_id=context["source"].id,
        capability=capability,
        requested_start=START,
        requested_end=END,
        max_attempts=max_attempts,
    )

    return unit


def claim(context):
    """I-claim ang operation gamit ang test worker."""

    operation = context["operations"].claim_next(
        worker_id="worker-a",
        lease_seconds=120,
    )

    assert operation is not None

    return operation


def start_attempt(context):
    """Simulan ang susunod na refresh unit."""

    result = context["units"].start_next(
        operation_id=context["operation"].id,
        worker_id="worker-a",
        lease_token=context["operation"].lease_token,
    )

    assert result is not None

    return result


def finish_attempt(
    context,
    unit,
    attempt,
    *,
    status="completed",
    failure_code=None,
    retry_delay_seconds=None,
):
    """Tapusin ang synthetic attempt para sa lifecycle tests."""

    return context["units"].finish_attempt(
        operation_id=context["operation"].id,
        unit_id=unit.id,
        attempt_id=attempt.id,
        worker_id="worker-a",
        lease_token=context["operation"].lease_token,
        execution_token=attempt.execution_token,
        status=status,
        counts=ImportOutcomeCounts(),
        failure_code=failure_code,
        retry_delay_seconds=retry_delay_seconds,
    )


def settle(context):
    """I-settle ang kasalukuyang operation."""

    return context["lifecycle"].settle_owned(
        operation_id=context["operation"].id,
        worker_id="worker-a",
        lease_token=context["operation"].lease_token,
    )


def expire_lease(db_session, operation):
    """Gawing expired ang lease para sa recovery test."""

    now = db_session.scalar(select(func.clock_timestamp()))

    operation.lease_expires_at = now - timedelta(seconds=1)

    db_session.flush()


def make_execution_context(
    context,
    unit,
    attempt,
):
    """Gumawa ng context gamit ang valid ownership identifiers."""

    return EconomicExecutionContext(
        operation_id=context["operation"].id,
        unit_id=unit.id,
        attempt_id=attempt.id,
        worker_id="worker-a",
        lease_token=context["operation"].lease_token,
        execution_token=attempt.execution_token,
    )


def make_article():
    """Gumawa ng synthetic economic news article."""

    return EconomicNewsArticleContract(
        headline="Synthetic economic policy announcement",
        category=EconomicNewsCategory.MONETARY_POLICY,
        description="Integration test article.",
        provenance=EconomicProvenance(
            provider_code="test_lifecycle_provider",
            publisher="Test Publisher",
            source_url="https://example.com/lifecycle-news",
            retrieved_at=END,
            published_at=EconomicTimestamp(
                value=END - timedelta(hours=1),
                precision=TimestampPrecision.MINUTE,
            ),
        ),
    )


class TestEconomicRefreshLifecycle:
    """Mga test para sa operation finalization at recovery."""

    def test_complete_operation(
        self,
        lifecycle_context,
    ):
        """Dapat completed kapag completed ang lahat ng units."""

        add_unit(lifecycle_context)
        claim(lifecycle_context)

        unit, attempt = start_attempt(lifecycle_context)

        finish_attempt(
            lifecycle_context,
            unit,
            attempt,
        )

        operation = settle(lifecycle_context)

        assert operation.status == "completed"
        assert operation.completed_at is not None
        assert operation.worker_id is None
        assert operation.lease_token is None
        assert operation.lease_expires_at is None

    def test_failed_operation(
        self,
        lifecycle_context,
    ):
        """Dapat failed kapag failed ang lahat ng units."""

        add_unit(lifecycle_context)
        claim(lifecycle_context)

        unit, attempt = start_attempt(lifecycle_context)

        finish_attempt(
            lifecycle_context,
            unit,
            attempt,
            status="failed",
            failure_code="provider_error",
        )

        operation = settle(lifecycle_context)

        assert operation.status == "failed"
        assert operation.completed_at is not None
        assert operation.lease_token is None

    def test_partial_operation(
        self,
        lifecycle_context,
    ):
        """Partial ang operation na may success at failure."""

        add_unit(
            lifecycle_context,
            capability="calendar",
        )

        add_unit(
            lifecycle_context,
            capability="news",
        )

        claim(lifecycle_context)

        first_unit, first_attempt = start_attempt(lifecycle_context)

        finish_attempt(
            lifecycle_context,
            first_unit,
            first_attempt,
        )

        second_unit, second_attempt = start_attempt(lifecycle_context)

        finish_attempt(
            lifecycle_context,
            second_unit,
            second_attempt,
            status="failed",
            failure_code="provider_error",
        )

        operation = settle(lifecycle_context)

        assert operation.status == "partial"
        assert operation.completed_at is not None

    def test_keep_running_when_ready_units_remain(
        self,
        lifecycle_context,
    ):
        """Panatilihin ang ownership kung may pending work pa."""

        add_unit(
            lifecycle_context,
            capability="calendar",
        )

        add_unit(
            lifecycle_context,
            capability="news",
        )

        claim(lifecycle_context)

        unit, attempt = start_attempt(lifecycle_context)

        finish_attempt(
            lifecycle_context,
            unit,
            attempt,
        )

        operation = settle(lifecycle_context)

        assert operation.status == "running"
        assert operation.worker_id == "worker-a"

    def test_release_for_retry_wait(
        self,
        lifecycle_context,
    ):
        """I-release ang worker habang naghihintay ng retry."""

        add_unit(lifecycle_context)
        claim(lifecycle_context)

        unit, attempt = start_attempt(lifecycle_context)

        finish_attempt(
            lifecycle_context,
            unit,
            attempt,
            status="failed",
            failure_code="provider_timeout",
            retry_delay_seconds=300,
        )

        operation = settle(lifecycle_context)

        assert operation.status == "retry_wait"
        assert operation.completed_at is None
        assert operation.worker_id is None
        assert operation.lease_token is None

    def test_reject_finalization_with_running_attempt(
        self,
        lifecycle_context,
    ):
        """Hindi dapat i-finalize ang unfinished operation."""

        add_unit(lifecycle_context)
        claim(lifecycle_context)
        start_attempt(lifecycle_context)

        with pytest.raises(EconomicDataConflictError):
            settle(lifecycle_context)

    def test_recover_expired_attempt(
        self,
        db_session,
        lifecycle_context,
    ):
        """Dapat ma-recover ang abandoned attempt."""

        add_unit(lifecycle_context)
        operation = claim(lifecycle_context)

        unit, attempt = start_attempt(lifecycle_context)

        expire_lease(db_session, operation)

        recovered = lifecycle_context["lifecycle"].recover_expired(
            retry_delay_seconds=30
        )

        assert recovered is not None
        assert recovered.status == "retry_wait"
        assert recovered.worker_id is None
        assert recovered.lease_token is None

        assert unit.status == "retry_wait"
        assert unit.next_retry_at is not None

        assert attempt.status == "failed"
        assert attempt.failure_code == "worker_lease_expired"
        assert attempt.completed_at is not None

    def test_recover_exhausted_attempt(
        self,
        db_session,
        lifecycle_context,
    ):
        """Dapat terminal failure kapag ubos na ang attempts."""

        add_unit(
            lifecycle_context,
            max_attempts=1,
        )

        operation = claim(lifecycle_context)

        unit, attempt = start_attempt(lifecycle_context)

        expire_lease(db_session, operation)

        recovered = lifecycle_context["lifecycle"].recover_expired()

        assert recovered is not None
        assert recovered.status == "failed"
        assert recovered.completed_at is not None

        assert unit.status == "failed"
        assert unit.next_retry_at is None
        assert attempt.status == "failed"

    def test_recovery_preserves_completed_units(
        self,
        db_session,
        lifecycle_context,
    ):
        """Hindi dapat i-reset ang completed units."""

        add_unit(
            lifecycle_context,
            capability="calendar",
        )

        add_unit(
            lifecycle_context,
            capability="news",
        )

        operation = claim(lifecycle_context)

        completed_unit, completed_attempt = start_attempt(lifecycle_context)

        finish_attempt(
            lifecycle_context,
            completed_unit,
            completed_attempt,
        )

        running_unit, running_attempt = start_attempt(lifecycle_context)

        expire_lease(db_session, operation)

        recovered = lifecycle_context["lifecycle"].recover_expired()

        assert recovered is not None

        assert completed_unit.status == "completed"
        assert completed_attempt.status == "completed"

        assert running_unit.status == "retry_wait"
        assert running_attempt.status == "failed"

    def test_recover_crash_before_unit_start(
        self,
        db_session,
        lifecycle_context,
    ):
        """Dapat ma-release ang worker kahit wala pang attempt."""

        unit = add_unit(lifecycle_context)
        operation = claim(lifecycle_context)

        expire_lease(db_session, operation)

        recovered = lifecycle_context["lifecycle"].recover_expired()

        assert recovered is not None
        assert recovered.status == "retry_wait"
        assert unit.status == "pending"

        assert lifecycle_context["units"].list_attempts(unit.id) == []

        reclaimed = lifecycle_context["operations"].claim_next(
            worker_id="worker-b",
            lease_seconds=60,
        )

        assert reclaimed is not None
        assert reclaimed.worker_id == "worker-b"

    def test_recovery_ignores_valid_lease(
        self,
        lifecycle_context,
    ):
        """Hindi dapat i-recover ang valid worker lease."""

        add_unit(lifecycle_context)
        claim(lifecycle_context)

        result = lifecycle_context["lifecycle"].recover_expired()

        assert result is None

    def test_recovery_rejects_committed_evidence(
        self,
        db_session,
        lifecycle_context,
    ):
        """Dapat mag-fail closed kapag inconsistent ang evidence."""

        add_unit(lifecycle_context)
        operation = claim(lifecycle_context)

        unit, attempt = start_attempt(lifecycle_context)

        # Synthetic inconsistent state para sa recovery safety test.
        EconomicNewsRepository(db_session).append_article(
            source_id=unit.source_id,
            import_attempt_id=attempt.id,
            article_key="unexpected-evidence",
            article=make_article(),
        )

        expire_lease(db_session, operation)

        with pytest.raises(EconomicDataConflictError):
            lifecycle_context["lifecycle"].recover_expired()

        assert operation.status == "running"
        assert attempt.status == "running"


class TestFencedEconomicPersistence:
    """Mga test para sa ownership-protected data writes."""

    def test_persist_news_and_finish_attempt(
        self,
        db_session,
        lifecycle_context,
    ):
        """Dapat magkasama ang article persistence at completion."""

        add_unit(lifecycle_context)
        claim(lifecycle_context)

        unit, attempt = start_attempt(lifecycle_context)

        context = make_execution_context(
            lifecycle_context,
            unit,
            attempt,
        )

        service = EconomicImportPersistenceService(db_session)

        def write_records(writer):
            """Mag-save ng synthetic article at outcome counters."""

            _, created = writer.append_news(
                make_article(),
                article_key="news-001",
            )

            assert created is True

            return ImportOutcomeCounts(
                received_count=1,
                inserted_count=1,
            )

        unit, attempt = service.persist_and_finish(
            context=context,
            write_records=write_records,
        )

        article = EconomicNewsRepository(db_session).get_by_key(
            unit.source_id,
            "news-001",
        )

        assert article is not None
        assert article.import_attempt_id == attempt.id
        assert unit.status == "completed"
        assert attempt.status == "completed"
        assert attempt.inserted_count == 1

    def test_reject_invalid_execution_token(
        self,
        db_session,
        lifecycle_context,
    ):
        """Hindi dapat tumakbo ang callback kung invalid ang token."""

        add_unit(lifecycle_context)
        claim(lifecycle_context)

        unit, attempt = start_attempt(lifecycle_context)

        context = replace(
            make_execution_context(
                lifecycle_context,
                unit,
                attempt,
            ),
            execution_token=uuid4(),
        )

        callback_called = False

        def write_records(writer):
            """Tukuyin kung maling na-execute ang callback."""

            nonlocal callback_called

            callback_called = True

            return ImportOutcomeCounts()

        service = EconomicImportPersistenceService(db_session)

        with pytest.raises(EconomicRefreshOwnershipError):
            service.persist_and_finish(
                context=context,
                write_records=write_records,
            )

        assert callback_called is False

    def test_rollback_when_finalization_fails(
        self,
        db_session,
        lifecycle_context,
    ):
        """Dapat ma-rollback ang article kapag invalid ang outcome."""

        add_unit(lifecycle_context)
        claim(lifecycle_context)

        unit, attempt = start_attempt(lifecycle_context)

        context = make_execution_context(
            lifecycle_context,
            unit,
            attempt,
        )

        service = EconomicImportPersistenceService(db_session)

        def write_records(writer):
            """Mag-save ng article at magbalik ng invalid status result."""

            writer.append_news(
                make_article(),
                article_key="rollback-test",
            )

            return ImportOutcomeCounts(
                received_count=2,
                inserted_count=1,
                rejected_count=1,
            )

        # Hindi maaaring completed kung may rejected records.
        with pytest.raises(InvalidEconomicContractError):
            service.persist_and_finish(
                context=context,
                write_records=write_records,
                status="completed",
            )

        article = EconomicNewsRepository(db_session).get_by_key(
            unit.source_id,
            "rollback-test",
        )

        assert article is None

        stored_attempt = lifecycle_context["units"].get_attempt(attempt.id)

        assert stored_attempt is not None
        assert stored_attempt.status == "running"

    def test_reject_expired_worker_persistence(
        self,
        db_session,
        lifecycle_context,
    ):
        """Hindi dapat makapagsulat ang expired worker."""

        add_unit(lifecycle_context)

        operation = claim(lifecycle_context)

        unit, attempt = start_attempt(lifecycle_context)

        context = make_execution_context(
            lifecycle_context,
            unit,
            attempt,
        )

        expire_lease(db_session, operation)

        service = EconomicImportPersistenceService(db_session)

        def write_records(writer):
            """Hindi dapat maabot ang protected callback."""

            pytest.fail("Expired worker reached persistence callback.")

        with pytest.raises(EconomicRefreshOwnershipError):
            service.persist_and_finish(
                context=context,
                write_records=write_records,
            )
