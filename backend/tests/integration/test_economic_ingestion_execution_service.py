"""Integration tests for economic ingestion execution."""

from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.economic_context.exceptions import (
    EconomicProviderAuthenticationError,
    EconomicProviderTimeoutError,
    EconomicRefreshOwnershipError,
)
from app.economic_context.provider_contracts import (
    EconomicProviderBatch,
    EconomicProviderCapability,
    EconomicProviderRequest,
    ProviderCoverage,
)
from app.economic_context.provider_registry import (
    EconomicProviderRegistry,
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
from app.services.economic_ingestion_execution_service import (
    EconomicIngestionExecutionService,
)

PROVIDER_CODE = "federal_reserve"

WORKER_ID = "economic-test-worker"

START = datetime(2026, 1, 1, tzinfo=UTC)

END = START + timedelta(days=30)


@pytest.fixture
def execution_session_factory(
    db_connection: Connection,
) -> sessionmaker[Session]:
    """Gumawa ng sessions na isolated sa test transaction."""

    return sessionmaker(
        bind=db_connection,
        autoflush=False,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )


@pytest.fixture
def provider() -> Mock:
    """Gumawa ng fake provider na walang external HTTP calls."""

    fake = Mock()

    fake.code = PROVIDER_CODE

    fake.capabilities = frozenset(
        {
            EconomicProviderCapability.CALENDAR,
            EconomicProviderCapability.OBSERVATIONS,
            EconomicProviderCapability.NEWS,
        }
    )

    def fetch(
        request: EconomicProviderRequest,
    ) -> EconomicProviderBatch:
        """Ibalik ang valid synthetic empty batch."""

        return EconomicProviderBatch(
            provider_code=PROVIDER_CODE,
            request=request,
            coverage=ProviderCoverage.COMPLETE,
        )

    fake.fetch.side_effect = fetch

    return fake


@pytest.fixture
def execution_service(
    execution_session_factory,
    provider,
) -> EconomicIngestionExecutionService:
    """Ihanda ang execution service gamit ang fake provider."""

    return EconomicIngestionExecutionService(
        execution_session_factory,
        EconomicProviderRegistry([provider]),
    )


def enqueue_operation(
    factory: sessionmaker[Session],
    *,
    capabilities: tuple[str, ...] = ("calendar",),
) -> int:
    """Mag-register ng source at pending refresh units."""

    with factory.begin() as session:
        sources = EconomicSourceRepository(session)

        source, _ = sources.register(
            code=PROVIDER_CODE,
            name="Board of Governors of the Federal Reserve System",
            website_url="https://www.federalreserve.gov/",
        )

        sources.set_active(
            source_id=source.id,
            is_active=True,
        )

        operation, _ = EconomicRefreshOperationRepository(session).enqueue(
            requested_start=START,
            requested_end=END,
        )

        units = EconomicRefreshUnitRepository(session)

        for capability in capabilities:
            units.add_unit(
                operation_id=operation.id,
                source_id=source.id,
                capability=capability,
                requested_start=START,
                requested_end=END,
            )

        return operation.id


def test_no_pending_operation(
    execution_service,
    provider,
) -> None:
    """Walang provider request kung walang pending operation."""

    result = execution_service.execute_next(
        worker_id=WORKER_ID,
    )

    assert result is None

    provider.fetch.assert_not_called()


def test_successful_operation(
    execution_service,
    execution_session_factory,
    provider,
) -> None:
    """Dapat matapos ang lahat ng successful units."""

    operation_id = enqueue_operation(
        execution_session_factory,
        capabilities=(
            "calendar",
            "observations",
            "news",
        ),
    )

    result = execution_service.execute_next(
        worker_id=WORKER_ID,
    )

    assert result is not None
    assert result.operation_id == operation_id
    assert result.status == "completed"

    assert provider.fetch.call_count == 3

    with execution_session_factory() as session:
        operation = EconomicRefreshOperationRepository(session).get_by_id(operation_id)

        assert operation.status == "completed"
        assert operation.worker_id is None
        assert operation.lease_token is None

        repository = EconomicRefreshUnitRepository(session)

        units = repository.list_units(operation_id)

        assert len(units) == 3

        for unit in units:
            assert unit.status == "completed"

            attempts = repository.list_attempts(unit.id)

            assert len(attempts) == 1
            assert attempts[0].status == "completed"


def test_timeout_schedules_retry(
    execution_service,
    execution_session_factory,
    provider,
) -> None:
    """Dapat magkaroon ng persisted retry schedule ang timeout."""

    operation_id = enqueue_operation(execution_session_factory)

    provider.fetch.side_effect = EconomicProviderTimeoutError("Synthetic timeout.")

    result = execution_service.execute_next(
        worker_id=WORKER_ID,
    )

    assert result is not None
    assert result.status == "retry_wait"

    with execution_session_factory() as session:
        repository = EconomicRefreshUnitRepository(session)

        unit = repository.list_units(operation_id)[0]

        assert unit.status == "retry_wait"
        assert unit.next_retry_at is not None

        attempts = repository.list_attempts(unit.id)

        assert len(attempts) == 1
        assert attempts[0].status == "failed"
        assert attempts[0].failure_code is not None

    # Hindi pa eligible habang naghihintay ng retry.
    assert (
        execution_service.execute_next(
            worker_id=WORKER_ID,
        )
        is None
    )

    assert provider.fetch.call_count == 1


def test_suspended_provider_skips_remaining_requests(
    execution_service,
    execution_session_factory,
    provider,
) -> None:
    """Hindi na dapat tawagan ang suspended provider."""

    operation_id = enqueue_operation(
        execution_session_factory,
        capabilities=(
            "calendar",
            "observations",
            "news",
        ),
    )

    provider.fetch.side_effect = EconomicProviderAuthenticationError(
        "Synthetic access denial."
    )

    result = execution_service.execute_next(
        worker_id=WORKER_ID,
    )

    assert result is not None
    assert result.status == "failed"

    # Isang request lamang bago ma-suspend ang source.
    assert provider.fetch.call_count == 1

    with execution_session_factory() as session:
        source = EconomicSourceRepository(session).get_by_code(PROVIDER_CODE)

        assert source is not None
        assert source.is_active is False

        units = EconomicRefreshUnitRepository(session).list_units(operation_id)

        assert len(units) == 3

        assert all(unit.status == "failed" for unit in units)


def test_fetch_runs_outside_service_transaction(
    execution_service,
    execution_session_factory,
    db_connection,
    provider,
) -> None:
    """Walang ingestion savepoint habang kinukuha ang provider data."""

    enqueue_operation(execution_session_factory)

    def fetch(
        request: EconomicProviderRequest,
    ) -> EconomicProviderBatch:
        """I-check na sarado ang service transaction."""

        assert not db_connection.in_nested_transaction()

        return EconomicProviderBatch(
            provider_code=PROVIDER_CODE,
            request=request,
            coverage=ProviderCoverage.COMPLETE,
        )

    provider.fetch.side_effect = fetch

    result = execution_service.execute_next(
        worker_id=WORKER_ID,
    )

    assert result is not None
    assert result.status == "completed"


def test_expired_lease_prevents_persistence(
    execution_service,
    execution_session_factory,
    provider,
) -> None:
    """Hindi dapat makapagsulat ang worker na expired ang lease."""

    operation_id = enqueue_operation(execution_session_factory)

    def fetch(
        request: EconomicProviderRequest,
    ) -> EconomicProviderBatch:
        """I-simulate ang lease expiration habang nagfe-fetch."""

        with execution_session_factory.begin() as session:
            operation = EconomicRefreshOperationRepository(session).get_by_id(
                operation_id
            )

            operation.lease_expires_at = datetime(2000, 1, 1, tzinfo=UTC)

        return EconomicProviderBatch(
            provider_code=PROVIDER_CODE,
            request=request,
            coverage=ProviderCoverage.COMPLETE,
        )

    provider.fetch.side_effect = fetch

    with pytest.raises(EconomicRefreshOwnershipError):
        execution_service.execute_next(
            worker_id=WORKER_ID,
        )

    with execution_session_factory() as session:
        repository = EconomicRefreshUnitRepository(session)

        unit = repository.list_units(operation_id)[0]

        attempt = repository.list_attempts(unit.id)[0]

        # Ang recovery service ang dapat mag-finalize nito.
        assert unit.status == "running"
        assert attempt.status == "running"
        assert attempt.inserted_count == 0


def test_database_failure_is_not_provider_failure(
    execution_service,
    execution_session_factory,
    monkeypatch,
) -> None:
    """Hindi dapat i-classify ang DB error bilang provider failure."""

    operation_id = enqueue_operation(execution_session_factory)

    def fail_persistence(
        self,
        **kwargs,
    ):
        """I-simulate ang database persistence failure."""

        raise SQLAlchemyError("Synthetic database failure.")

    monkeypatch.setattr(
        EconomicBatchPersistenceService,
        "persist",
        fail_persistence,
    )

    with pytest.raises(SQLAlchemyError):
        execution_service.execute_next(
            worker_id=WORKER_ID,
        )

    with execution_session_factory() as session:
        repository = EconomicRefreshUnitRepository(session)

        unit = repository.list_units(operation_id)[0]

        attempt = repository.list_attempts(unit.id)[0]

        assert attempt.status == "running"
        assert attempt.failure_code is None
