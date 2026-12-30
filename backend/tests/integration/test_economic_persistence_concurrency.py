"""Independent transaction tests for economic persistence."""

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from threading import Barrier, Event, current_thread
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.economic_context.contracts import (
    EconomicCountry,
    EconomicEventStatus,
    EconomicEventType,
    EconomicIndicator,
    EconomicNewsCategory,
    EconomicProvenance,
    EconomicTimestamp,
    EconomicValueType,
    TimestampPrecision,
)
from app.economic_context.contracts import (
    EconomicEvent as EconomicEventContract,
)
from app.economic_context.contracts import (
    EconomicNewsArticle as EconomicNewsArticleContract,
)
from app.economic_context.contracts import (
    EconomicObservation as EconomicObservationContract,
)
from app.economic_context.exceptions import (
    EconomicRefreshOwnershipError,
)
from app.economic_context.provider_contracts import (
    EconomicProviderBatch,
    EconomicProviderCapability,
    ProviderCoverage,
)
from app.economic_context.provider_registry import (
    EconomicProviderRegistry,
)
from app.models.economic_context import (
    EconomicEvent,
    EconomicEventVersion,
    EconomicNewsArticle,
    EconomicObservation,
    EconomicObservationVersion,
    EconomicSource,
)
from app.models.economic_refresh import (
    EconomicImportAttempt,
    EconomicRefreshOperation,
    EconomicRefreshUnit,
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
from app.services.economic_ingestion_execution_service import (
    EconomicIngestionExecutionService,
)
from app.services.economic_ingestion_worker import (
    EconomicIngestionWorker,
)

START = datetime(2026, 2, 1, tzinfo=UTC)
END = datetime(2026, 2, 11, tzinfo=UTC)


ECONOMIC_MODELS = (
    EconomicSource,
    EconomicEvent,
    EconomicRefreshOperation,
    EconomicRefreshUnit,
    EconomicImportAttempt,
    EconomicEventVersion,
    EconomicObservation,
    EconomicObservationVersion,
    EconomicNewsArticle,
)


class RollbackProbeError(Exception):
    """Synthetic exception para subukan ang outer rollback."""


@pytest.fixture
def isolated_engine(
    test_engine: Engine,
) -> Iterator[Engine]:
    """Gumawa ng isolated schema para sa real transaction tests."""

    schema_name = f"economic_test_{uuid4().hex}"

    metadata = EconomicSource.__table__.metadata

    tables = [model.__table__ for model in ECONOMIC_MODELS]

    # Tiyaking test database lamang ang ginagamit.
    with test_engine.begin() as connection:
        database = connection.scalar(text("SELECT current_database()"))

        if database != "marketlens_test":
            raise RuntimeError(
                "Refusing to create an isolated schema outside marketlens_test."
            )

        connection.execute(CreateSchema(schema_name))

        isolated_connection = connection.execution_options(
            schema_translate_map={
                None: schema_name,
            }
        )

        metadata.create_all(
            bind=isolated_connection,
            tables=tables,
            checkfirst=False,
        )

    engine = test_engine.execution_options(
        schema_translate_map={
            None: schema_name,
        }
    )

    try:
        yield engine

    finally:
        # Burahin lamang ang unique schema ng kasalukuyang test.
        with test_engine.begin() as connection:
            database = connection.scalar(text("SELECT current_database()"))

            if database != "marketlens_test":
                raise RuntimeError("Unsafe database during test cleanup.")

            connection.execute(
                DropSchema(
                    schema_name,
                    cascade=True,
                )
            )


@contextmanager
def transaction(
    engine: Engine,
) -> Iterator[Session]:
    """Gumawa ng independent session na may real transaction."""

    with Session(
        bind=engine,
        autoflush=False,
        expire_on_commit=False,
    ) as session:
        with session.begin():
            # Limitahan ang paghihintay kapag may database lock.
            session.execute(text("SET LOCAL lock_timeout = '5s'"))

            session.execute(text("SET LOCAL statement_timeout = '10s'"))

            yield session


def seed_operation(
    engine: Engine,
    *,
    capability: str = "news",
    max_attempts: int = 3,
) -> int:
    """Gumawa at i-commit ang operation at refresh unit."""

    with transaction(engine) as session:
        source = EconomicSource(
            code="test_concurrency_provider",
            name="Test Concurrency Provider",
            is_active=True,
        )

        session.add(source)
        session.flush()

        operations = EconomicRefreshOperationRepository(session)

        units = EconomicRefreshUnitRepository(session)

        operation, created = operations.enqueue(
            requested_start=START,
            requested_end=END,
        )

        assert created is True

        units.add_unit(
            operation_id=operation.id,
            source_id=source.id,
            capability=capability,
            requested_start=START,
            requested_end=END,
            max_attempts=max_attempts,
        )

        return operation.id


def claim_and_start(
    engine: Engine,
    *,
    worker_id: str,
) -> EconomicExecutionContext:
    """I-claim at simulan ang attempt sa committed transaction."""

    with transaction(engine) as session:
        operations = EconomicRefreshOperationRepository(session)

        units = EconomicRefreshUnitRepository(session)

        operation = operations.claim_next(
            worker_id=worker_id,
            lease_seconds=120,
        )

        assert operation is not None

        result = units.start_next(
            operation_id=operation.id,
            worker_id=worker_id,
            lease_token=operation.lease_token,
        )

        assert result is not None

        unit, attempt = result

        return EconomicExecutionContext(
            operation_id=operation.id,
            unit_id=unit.id,
            attempt_id=attempt.id,
            worker_id=worker_id,
            lease_token=operation.lease_token,
            execution_token=attempt.execution_token,
        )


def make_provenance() -> EconomicProvenance:
    """Gumawa ng synthetic provenance para sa test records."""

    return EconomicProvenance(
        provider_code="test_concurrency_provider",
        publisher="Test Publisher",
        source_url="https://example.com/economic-release",
        retrieved_at=END,
        published_at=EconomicTimestamp(
            value=END - timedelta(hours=1),
            precision=TimestampPrecision.MINUTE,
        ),
    )


def make_article() -> EconomicNewsArticleContract:
    """Gumawa ng synthetic news article."""

    return EconomicNewsArticleContract(
        headline="Synthetic economic announcement",
        description="Independent transaction test article.",
        category=EconomicNewsCategory.MONETARY_POLICY,
        provenance=make_provenance(),
    )


class TestEconomicOperationConcurrency:
    """Mga test para sa independent worker concurrency."""

    def test_concurrent_enqueue_creates_one_operation(
        self,
        isolated_engine,
    ):
        """Isang operation lamang ang dapat ma-create sabay man."""

        barrier = Barrier(2)

        def enqueue_worker():
            """Mag-request ng operation sa sariling transaction."""

            with transaction(isolated_engine) as session:
                backend_pid = session.scalar(text("SELECT pg_backend_pid()"))

                repository = EconomicRefreshOperationRepository(session)

                # Hintaying handa ang parehong database sessions.
                barrier.wait(timeout=5)

                operation, created = repository.enqueue(
                    requested_start=START,
                    requested_end=END,
                )

                return (
                    operation.id,
                    created,
                    backend_pid,
                )

        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(enqueue_worker)

            second = executor.submit(enqueue_worker)

            result_a = first.result(timeout=15)
            result_b = second.result(timeout=15)

        # Tiyaking magkaiba talaga ang database connections.
        assert result_a[2] != result_b[2]

        # Parehong operation ID ang dapat matanggap.
        assert result_a[0] == result_b[0]

        # Isa lamang ang dapat gumawa ng operation.
        assert sorted([result_a[1], result_b[1]]) == [False, True]

        with transaction(isolated_engine) as session:
            count = session.scalar(
                select(func.count()).select_from(EconomicRefreshOperation)
            )

            assert count == 1

    def test_claim_skips_independently_locked_operation(
        self,
        isolated_engine,
    ):
        """Hindi dapat makuha ng worker B ang locked operation."""

        operation_id = seed_operation(isolated_engine)

        with transaction(isolated_engine) as session_a:
            repository_a = EconomicRefreshOperationRepository(session_a)

            pid_a = session_a.scalar(text("SELECT pg_backend_pid()"))

            claimed = repository_a.claim_next(
                worker_id="worker-a",
                lease_seconds=120,
            )

            assert claimed is not None
            assert claimed.id == operation_id

            # Hindi pa committed ang transaction ni worker A.
            with transaction(isolated_engine) as session_b:
                repository_b = EconomicRefreshOperationRepository(session_b)

                pid_b = session_b.scalar(text("SELECT pg_backend_pid()"))

                assert pid_a != pid_b

                second = repository_b.claim_next(
                    worker_id="worker-b",
                    lease_seconds=120,
                )

                assert second is None

        # Makikita na rito ang committed ownership ni worker A.
        with transaction(isolated_engine) as session:
            operation = session.get(
                EconomicRefreshOperation,
                operation_id,
            )

            assert operation is not None
            assert operation.worker_id == "worker-a"
            assert operation.status == "running"


class TestEconomicTransactionIntegrity:
    """Mga test para sa real commits at outer rollbacks."""

    @pytest.mark.parametrize(
        "event_type,indicator,reference_period",
        [
            (
                EconomicEventType.CPI_RELEASE,
                EconomicIndicator.CPI_MOM,
                date(2026, 1, 1),
            ),
            (
                EconomicEventType.FED_RATE_DECISION,
                EconomicIndicator.FED_RATE_LOWER,
                None,
            ),
        ],
    )
    def test_fenced_event_observation_rollback_and_commit(
        self,
        isolated_engine,
        event_type,
        indicator,
        reference_period,
    ):
        """Dapat atomic ang event, observation at attempt outcome."""

        seed_operation(
            isolated_engine,
            capability="observations",
        )

        context = claim_and_start(
            isolated_engine,
            worker_id="worker-a",
        )

        event = EconomicEventContract(
            event_key="test-economic-event",
            country=EconomicCountry.US,
            event_type=event_type,
            title="Synthetic Economic Event",
            status=EconomicEventStatus.RELEASED,
            reference_period=reference_period,
            released_at=EconomicTimestamp(
                value=END - timedelta(hours=1),
                precision=TimestampPrecision.MINUTE,
            ),
            provenance=make_provenance(),
        )

        observation = EconomicObservationContract(
            event_key=event.event_key,
            indicator=indicator,
            value_type=EconomicValueType.ACTUAL,
            value=Decimal("0.3"),
            reference_period=reference_period,
            provenance=make_provenance(),
        )

        def write_records(writer):
            """Mag-save ng event, observation at duplicate record."""

            _, event_created = writer.append_event(
                event,
                version_key="v1",
            )

            assert event_created is True

            first, observation_created = writer.append_observation(
                observation,
                version_key="v1",
            )

            assert observation_created is True

            duplicate, duplicate_created = writer.append_observation(
                observation,
                version_key="v1",
            )

            assert duplicate_created is False
            assert duplicate.id == first.id

            return ImportOutcomeCounts(
                received_count=3,
                inserted_count=2,
                duplicate_count=1,
            )

        # Subukan ang rollback matapos ang successful persistence.
        with pytest.raises(RollbackProbeError):
            with transaction(isolated_engine) as session:
                service = EconomicImportPersistenceService(session)

                service.persist_and_finish(
                    context=context,
                    write_records=write_records,
                )

                # I-rollback ang buong transaction.
                raise RollbackProbeError()

        # Independent transaction: dapat walang naiwan na data.
        with transaction(isolated_engine) as session:
            for model in (
                EconomicEvent,
                EconomicEventVersion,
                EconomicObservation,
                EconomicObservationVersion,
            ):
                count = session.scalar(select(func.count()).select_from(model))

                assert count == 0

            attempt = session.get(
                EconomicImportAttempt,
                context.attempt_id,
            )

            unit = session.get(
                EconomicRefreshUnit,
                context.unit_id,
            )

            assert attempt is not None
            assert unit is not None

            assert attempt.status == "running"
            assert unit.status == "running"

        # Subukan muli at hayaang successful ang outer commit.
        with transaction(isolated_engine) as session:
            service = EconomicImportPersistenceService(session)

            service.persist_and_finish(
                context=context,
                write_records=write_records,
            )

        # Independent transaction: dapat visible ang committed data.
        with transaction(isolated_engine) as session:
            for model in (
                EconomicEvent,
                EconomicEventVersion,
                EconomicObservation,
                EconomicObservationVersion,
            ):
                count = session.scalar(select(func.count()).select_from(model))

                assert count == 1

            version = session.scalar(select(EconomicObservationVersion))

            assert version is not None
            assert version.value == Decimal("0.3")
            assert version.import_attempt_id == context.attempt_id

            attempt = session.get(
                EconomicImportAttempt,
                context.attempt_id,
            )

            assert attempt is not None
            assert attempt.status == "completed"
            assert attempt.received_count == 3
            assert attempt.inserted_count == 2
            assert attempt.duplicate_count == 1


class TestEconomicRecoveryConcurrency:
    """Mga test para sa recovery at stale worker protection."""

    def test_stale_worker_rejected_after_recovery(
        self,
        isolated_engine,
    ):
        """Dapat tanggihan ang lumang worker matapos ang recovery."""

        seed_operation(
            isolated_engine,
            capability="news",
        )

        old_context = claim_and_start(
            isolated_engine,
            worker_id="worker-a",
        )

        # Simulate worker failure sa hiwalay na transaction.
        with transaction(isolated_engine) as session:
            operations = EconomicRefreshOperationRepository(session)

            operation = operations.get_by_id(old_context.operation_id)

            assert operation is not None

            now = session.scalar(select(func.clock_timestamp()))

            operation.lease_expires_at = now - timedelta(seconds=1)

            session.flush()

            lifecycle = EconomicRefreshLifecycleRepository(session)

            recovered = lifecycle.recover_expired(retry_delay_seconds=30)

            assert recovered is not None
            assert recovered.status == "retry_wait"

            unit = session.get(
                EconomicRefreshUnit,
                old_context.unit_id,
            )

            assert unit is not None

            # Gawing due ang retry nang hindi gumagamit ng sleep.
            unit.next_retry_at = now - timedelta(seconds=1)

        # Bagong worker at execution token.
        new_context = claim_and_start(
            isolated_engine,
            worker_id="worker-b",
        )

        assert new_context.operation_id == old_context.operation_id

        assert new_context.lease_token != old_context.lease_token

        assert new_context.execution_token != old_context.execution_token

        def stale_callback(writer):
            """Hindi dapat umabot dito ang lumang worker."""

            pytest.fail("Stale worker reached persistence callback.")

        # Tiyaking rejected ang lumang execution.
        with pytest.raises(EconomicRefreshOwnershipError):
            with transaction(isolated_engine) as session:
                service = EconomicImportPersistenceService(session)

                service.persist_and_finish(
                    context=old_context,
                    write_records=stale_callback,
                )

        def write_records(writer):
            """Mag-save ng article gamit ang bagong valid worker."""

            _, created = writer.append_news(
                make_article(),
                article_key="recovery-news-001",
            )

            assert created is True

            return ImportOutcomeCounts(
                received_count=1,
                inserted_count=1,
            )

        # Dapat matagumpay ang persistence ng bagong worker.
        with transaction(isolated_engine) as session:
            service = EconomicImportPersistenceService(session)

            service.persist_and_finish(
                context=new_context,
                write_records=write_records,
            )

            lifecycle = EconomicRefreshLifecycleRepository(session)

            operation = lifecycle.settle_owned(
                operation_id=new_context.operation_id,
                worker_id=new_context.worker_id,
                lease_token=new_context.lease_token,
            )

            assert operation.status == "completed"

        # I-review ang final committed database state.
        with transaction(isolated_engine) as session:
            old_attempt = session.get(
                EconomicImportAttempt,
                old_context.attempt_id,
            )

            new_attempt = session.get(
                EconomicImportAttempt,
                new_context.attempt_id,
            )

            article = session.scalar(select(EconomicNewsArticle))

            assert old_attempt is not None
            assert new_attempt is not None
            assert article is not None

            assert old_attempt.status == "failed"
            assert old_attempt.failure_code == ("worker_lease_expired")

            assert new_attempt.status == "completed"
            assert new_attempt.attempt_number == 2

            assert article.import_attempt_id == new_attempt.id

            count = session.scalar(
                select(func.count()).select_from(EconomicNewsArticle)
            )

            assert count == 1


def make_worker_dependencies(
    engine: Engine,
):
    """Gumawa ng independent sessions at fake economic provider."""

    factory = sessionmaker(
        bind=engine,
        autoflush=False,
        expire_on_commit=False,
    )

    provider = Mock()

    provider.code = "test_concurrency_provider"

    provider.capabilities = frozenset(
        {
            EconomicProviderCapability.NEWS,
        }
    )

    def fetch(request):
        """Magbalik ng valid synthetic provider batch."""

        return EconomicProviderBatch(
            provider_code=provider.code,
            request=request,
            coverage=ProviderCoverage.COMPLETE,
        )

    provider.fetch.side_effect = fetch

    registry = EconomicProviderRegistry([provider])

    service = EconomicIngestionExecutionService(
        factory,
        registry,
        heartbeat_interval_seconds=0.05,
    )

    worker = EconomicIngestionWorker(
        factory,
        service,
    )

    return factory, provider, service, worker


def test_worker_remains_idle_without_work(
    isolated_engine,
):
    """Walang real provider call kung walang queued operation."""

    _, provider, _, worker = make_worker_dependencies(isolated_engine)

    result = worker.run_once()

    assert result is None

    provider.fetch.assert_not_called()


def test_economic_heartbeat_renews_during_fetch(
    isolated_engine,
    monkeypatch,
):
    """Dapat mag-renew ang heartbeat habang active ang fetch."""

    operation_id = seed_operation(isolated_engine)

    factory, provider, service, _ = make_worker_dependencies(isolated_engine)

    heartbeat_renewed = Event()

    original_renew = EconomicRefreshOperationRepository.renew_lease

    def tracked_renew(
        repository,
        **kwargs,
    ):
        """I-record ang renewal mula sa heartbeat thread."""

        result = original_renew(
            repository,
            **kwargs,
        )

        if current_thread().name == "economic-lease-heartbeat":
            heartbeat_renewed.set()

        return result

    monkeypatch.setattr(
        EconomicRefreshOperationRepository,
        "renew_lease",
        tracked_renew,
    )

    def slow_fetch(request):
        """Hintayin ang independent heartbeat bago magbalik."""

        assert heartbeat_renewed.wait(timeout=5)

        return EconomicProviderBatch(
            provider_code=provider.code,
            request=request,
            coverage=ProviderCoverage.COMPLETE,
        )

    provider.fetch.side_effect = slow_fetch

    result = service.execute_next(
        worker_id="heartbeat-test-worker",
        lease_seconds=120,
    )

    assert result is not None
    assert result.status == "completed"
    assert heartbeat_renewed.is_set()

    with factory() as session:
        operation = EconomicRefreshOperationRepository(session).get_by_id(operation_id)

        assert operation.status == "completed"
        assert operation.lease_token is None


def test_heartbeat_failure_prevents_finalization(
    isolated_engine,
    monkeypatch,
):
    """Bawal mag-finalize kapag nabigo ang heartbeat."""

    operation_id = seed_operation(isolated_engine)

    factory, provider, service, _ = make_worker_dependencies(isolated_engine)

    heartbeat_failed = Event()

    original_renew = EconomicRefreshOperationRepository.renew_lease

    def failing_renew(
        repository,
        **kwargs,
    ):
        """I-simulate ang database failure sa heartbeat."""

        if current_thread().name == "economic-lease-heartbeat":
            heartbeat_failed.set()

            raise SQLAlchemyError("Synthetic heartbeat database failure.")

        return original_renew(
            repository,
            **kwargs,
        )

    monkeypatch.setattr(
        EconomicRefreshOperationRepository,
        "renew_lease",
        failing_renew,
    )

    def fetch(request):
        """Magbalik ng batch pagkatapos mabigo ang heartbeat."""

        assert heartbeat_failed.wait(timeout=5)

        return EconomicProviderBatch(
            provider_code=provider.code,
            request=request,
            coverage=ProviderCoverage.COMPLETE,
        )

    provider.fetch.side_effect = fetch

    with pytest.raises(EconomicRefreshOwnershipError):
        service.execute_next(
            worker_id="failed-heartbeat-worker",
            lease_seconds=120,
        )

    with factory() as session:
        repository = EconomicRefreshUnitRepository(session)

        unit = repository.list_units(operation_id)[0]

        attempt = repository.list_attempts(unit.id)[0]

        assert unit.status == "running"
        assert attempt.status == "running"
        assert attempt.inserted_count == 0
        assert attempt.failure_code is None


def test_worker_recovers_and_resumes_abandoned_operation(
    isolated_engine,
):
    """Dapat ma-recover at ma-resume ang abandoned attempt."""

    operation_id = seed_operation(isolated_engine)

    context = claim_and_start(
        isolated_engine,
        worker_id="crashed-economic-worker",
    )

    factory, provider, _, worker = make_worker_dependencies(isolated_engine)

    # I-simulate ang worker crash nang walang aktuwal na paghihintay.
    with factory.begin() as session:
        operation = EconomicRefreshOperationRepository(session).get_by_id(operation_id)

        database_now = session.scalar(select(func.clock_timestamp()))

        operation.lease_expires_at = database_now - timedelta(seconds=1)

    # Recovery must schedule a retry rather than run immediately.
    result = worker.run_once()

    assert result is None

    provider.fetch.assert_not_called()

    with factory.begin() as session:
        repository = EconomicRefreshUnitRepository(session)

        unit = repository.get_unit(context.unit_id)

        attempt = repository.get_attempt(context.attempt_id)

        assert unit.status == "retry_wait"
        assert unit.next_retry_at is not None

        assert attempt.status == "failed"

        assert attempt.failure_code == "worker_lease_expired"

        # Gawing eligible ang retry nang hindi naghihintay ng 30s.
        database_now = session.scalar(select(func.clock_timestamp()))

        unit.next_retry_at = database_now - timedelta(seconds=1)

    result = worker.run_once()

    assert result is not None
    assert result.operation_id == operation_id
    assert result.status == "completed"

    assert provider.fetch.call_count == 1

    with factory() as session:
        repository = EconomicRefreshUnitRepository(session)

        attempts = repository.list_attempts(context.unit_id)

        assert len(attempts) == 2

        assert attempts[0].status == "failed"

        assert attempts[0].failure_code == "worker_lease_expired"

        assert attempts[1].status == "completed"

        assert attempts[1].attempt_number == 2
