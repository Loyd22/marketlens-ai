"""Integration tests para sa fenced economic failure handling."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.economic_context.exceptions import (
    EconomicProviderAuthenticationError,
    EconomicProviderRateLimitedError,
    EconomicProviderTimeoutError,
    EconomicRefreshOwnershipError,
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
from app.services.economic_import_failure_service import (
    EconomicImportFailureService,
)
from app.services.economic_import_persistence_service import (
    EconomicExecutionContext,
)


@pytest.fixture
def execution(db_session: Session):
    """Gumawa ng valid running economic import attempt."""

    start = datetime(2026, 3, 1, tzinfo=UTC)
    end = datetime(2026, 3, 10, tzinfo=UTC)

    sources = EconomicSourceRepository(db_session)

    operations = EconomicRefreshOperationRepository(db_session)

    units = EconomicRefreshUnitRepository(db_session)

    source, _ = sources.register(
        code=f"test_{uuid4().hex}",
        name="Synthetic Economic Provider",
    )

    sources.set_active(
        source_id=source.id,
        is_active=True,
    )

    operation, _ = operations.enqueue(
        requested_start=start,
        requested_end=end,
    )

    units.add_unit(
        operation_id=operation.id,
        source_id=source.id,
        capability="calendar",
        requested_start=start,
        requested_end=end,
        max_attempts=3,
    )

    claimed = operations.claim_next(
        worker_id="failure-test-worker",
        lease_seconds=120,
    )

    assert claimed is not None
    assert claimed.lease_token is not None

    started = units.start_next(
        operation_id=claimed.id,
        worker_id="failure-test-worker",
        lease_token=claimed.lease_token,
    )

    assert started is not None

    unit, attempt = started

    context = EconomicExecutionContext(
        operation_id=claimed.id,
        unit_id=unit.id,
        attempt_id=attempt.id,
        worker_id="failure-test-worker",
        lease_token=claimed.lease_token,
        execution_token=attempt.execution_token,
    )

    return context, source.id


def test_timeout_schedules_retry(
    db_session: Session,
    execution,
) -> None:
    """Dapat persisted ang retry schedule pagkatapos ng timeout."""

    context, _ = execution

    service = EconomicImportFailureService(db_session)

    unit, attempt = service.record_failure(
        context=context,
        error=EconomicProviderTimeoutError("synthetic timeout"),
    )

    assert unit.status == "retry_wait"
    assert attempt.status == "failed"
    assert attempt.failure_code == "provider_timeout"

    assert attempt.completed_at is not None

    assert unit.next_retry_at == (attempt.completed_at + timedelta(seconds=30))

    assert attempt.inserted_count == 0


def test_access_denial_suspends_source(
    db_session: Session,
    execution,
) -> None:
    """Dapat ma-deactivate ang provider kapag denied ang access."""

    context, source_id = execution

    service = EconomicImportFailureService(db_session)

    unit, attempt = service.record_failure(
        context=context,
        error=EconomicProviderAuthenticationError("synthetic forbidden"),
    )

    assert unit.status == "failed"
    assert attempt.status == "failed"
    assert unit.next_retry_at is None

    source = EconomicSourceRepository(db_session).get_by_id(source_id)

    assert source is not None
    assert source.is_active is False


def test_rate_limit_suspends_source(
    db_session: Session,
    execution,
) -> None:
    """I-suspend ang source sa halip na mag-retry sa cooldown."""

    context, source_id = execution

    unit, attempt = EconomicImportFailureService(db_session).record_failure(
        context=context,
        error=EconomicProviderRateLimitedError(
            "synthetic rate limit",
            retry_after_seconds=600,
        ),
    )

    assert unit.status == "failed"
    assert attempt.failure_code == "provider_rate_limited"
    assert unit.next_retry_at is None

    assert attempt.error_message is not None
    assert "600 seconds" in attempt.error_message

    source = EconomicSourceRepository(db_session).get_by_id(source_id)

    assert source is not None
    assert source.is_active is False


def test_stale_worker_cannot_suspend_provider(
    db_session: Session,
    execution,
) -> None:
    """Hindi maaaring mag-deactivate ng source ang stale worker."""

    context, source_id = execution

    stale_context = replace(
        context,
        execution_token=uuid4(),
    )

    with pytest.raises(EconomicRefreshOwnershipError):
        EconomicImportFailureService(db_session).record_failure(
            context=stale_context,
            error=EconomicProviderAuthenticationError("synthetic access denial"),
        )

    source = EconomicSourceRepository(db_session).get_by_id(source_id)

    assert source is not None
    assert source.is_active is True


def test_suspension_rolls_back_if_finalization_fails(
    db_session: Session,
    execution,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """I-rollback ang suspension kapag pumalya ang finalization."""

    context, source_id = execution

    def fail_finalization(
        repository,
        **kwargs,
    ):
        """Mag-simulate ng failed attempt finalization."""

        raise RuntimeError("Synthetic finalization failure.")

    monkeypatch.setattr(
        EconomicRefreshUnitRepository,
        "finish_attempt",
        fail_finalization,
    )

    with pytest.raises(RuntimeError):
        EconomicImportFailureService(db_session).record_failure(
            context=context,
            error=EconomicProviderAuthenticationError("synthetic access denial"),
        )

    source = EconomicSourceRepository(db_session).get_by_id(source_id)

    assert source is not None
    assert source.is_active is True

    attempt = EconomicRefreshUnitRepository(db_session).get_attempt(context.attempt_id)

    assert attempt is not None
    assert attempt.status == "running"
