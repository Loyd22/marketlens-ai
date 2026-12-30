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
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.api.economic_context_routes import (
    get_economic_provider_registry,
)
from app.core.database import get_session_factory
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
    ActiveEconomicRefreshConflictError,
    EconomicRefreshOwnershipError,
    EconomicRefreshUnavailableError,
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
from app.economic_context.provider_registry import (
    EconomicProviderRegistry,
)
from app.main import app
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
from app.repositories.economic_context_query_repository import (
    EconomicContextQueryRepository,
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
from app.schemas.economic_refresh import (
    EconomicRefreshRequest,
)
from app.services.economic_context_query_service import (
    EconomicContextQueryService,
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
from app.services.economic_refresh_progress_service import (
    EconomicRefreshOperationNotFoundError,
    EconomicRefreshProgressService,
)
from app.services.economic_refresh_registration_service import (
    EconomicRefreshRegistrationService,
)
from app.services.economic_source_initialization_service import (
    EconomicSourceInitializationService,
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


def test_economic_query_uses_consistent_read_only_snapshot(
    isolated_engine,
    monkeypatch,
):
    """Hindi nagbabago ang query snapshot habang may concurrent writer."""

    seed_operation(
        isolated_engine,
        capability="news",
    )

    factory = sessionmaker(
        bind=isolated_engine,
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

    registry = EconomicProviderRegistry([provider])

    service = EconomicContextQueryService(
        factory,
        registry,
    )

    original_list_sources = EconomicContextQueryRepository.list_sources

    writer_committed = False

    def list_sources_with_concurrent_writer(
        repository,
    ):
        """Mag-commit ng bagong attempt habang active ang reader."""

        nonlocal writer_committed

        # Tiyaking totoong read-only at repeatable-read ang transaction.
        isolation = repository._session.scalar(text("SHOW transaction_isolation"))

        read_only = repository._session.scalar(text("SHOW transaction_read_only"))

        assert isolation == "repeatable read"

        assert read_only == "on"

        sources = original_list_sources(repository)

        if not writer_committed:
            # Gumamit ng independent transaction para sa writer.
            claim_and_start(
                isolated_engine,
                worker_id="snapshot-test-writer",
            )

            writer_committed = True

        return sources

    monkeypatch.setattr(
        EconomicContextQueryRepository,
        "list_sources",
        list_sources_with_concurrent_writer,
    )

    first = service.list_sources()

    first_source = next(
        source
        for source in first.sources
        if source.provider_code == "test_concurrency_provider"
    )

    assert writer_committed is True

    assert len(first_source.freshness) == 1

    # Hindi pa visible ang newly committed attempt sa first snapshot.
    assert first_source.freshness[0].last_attempt_at is None

    second = service.list_sources()

    second_source = next(
        source
        for source in second.sources
        if source.provider_code == "test_concurrency_provider"
    )

    # Visible na ang committed attempt sa bagong snapshot.
    assert second_source.freshness[0].last_attempt_status == "running"

    assert second_source.freshness[0].last_attempt_at is not None

    provider.fetch.assert_not_called()


def make_refresh_api_services(
    engine: Engine,
    *,
    source_active: bool = True,
    register_source: bool = True,
):
    """Gumawa ng real database services at fake provider adapter."""

    factory = sessionmaker(
        bind=engine,
        autoflush=False,
        expire_on_commit=False,
    )

    provider = Mock()

    provider.code = "test_concurrency_provider"

    provider.capabilities = frozenset(
        {
            EconomicProviderCapability.CALENDAR,
            EconomicProviderCapability.OBSERVATIONS,
            EconomicProviderCapability.NEWS,
        }
    )

    registry = EconomicProviderRegistry([provider])

    if register_source:
        with factory.begin() as session:
            session.add(
                EconomicSource(
                    code=provider.code,
                    name="Test Concurrency Provider",
                    is_active=source_active,
                )
            )

    registration = EconomicRefreshRegistrationService(
        factory,
        registry,
    )

    progress = EconomicRefreshProgressService(factory)

    return (
        factory,
        provider,
        registration,
        progress,
    )


def make_refresh_api_request():
    """Gumawa ng bounded historical refresh request."""

    return EconomicRefreshRequest(
        requested_start=START,
        requested_end=END,
    )


def test_refresh_registration_commits_and_reuses_operation(
    isolated_engine,
):
    """Dapat durable at duplicate-safe ang refresh registration."""

    (
        _,
        provider,
        registration,
        progress,
    ) = make_refresh_api_services(isolated_engine)

    first = registration.register(make_refresh_api_request())

    second = registration.register(make_refresh_api_request())

    assert first.created is True

    assert second.created is False

    assert first.operation_id == second.operation_id

    assert first.unit_ids == second.unit_ids

    assert len(first.unit_ids) == 3

    active = progress.get_active()

    assert active is not None

    assert active.operation_id == first.operation_id

    assert active.status == "pending"

    assert active.progress.pending == 3

    assert active.progress.progress_percentage == 0

    assert active.counts.received_count == 0

    latest = progress.get_latest()

    assert latest is not None

    assert latest.operation_id == first.operation_id

    provider.fetch.assert_not_called()


def test_refresh_registration_rejects_conflicting_range(
    isolated_engine,
):
    """I-reject ang different request habang may active operation."""

    (
        _,
        _,
        registration,
        progress,
    ) = make_refresh_api_services(isolated_engine)

    first = registration.register(make_refresh_api_request())

    with pytest.raises(ActiveEconomicRefreshConflictError):
        registration.register(
            EconomicRefreshRequest(
                requested_start=START,
                requested_end=END + timedelta(days=1),
            )
        )

    active = progress.get_active()

    assert active.operation_id == first.operation_id


@pytest.mark.parametrize(
    "register_source",
    [True, False],
)
def test_refresh_registration_unavailable_provider(
    isolated_engine,
    register_source,
):
    """Walang orphan refresh kapag unavailable ang provider."""

    (
        _,
        provider,
        registration,
        progress,
    ) = make_refresh_api_services(
        isolated_engine,
        source_active=False,
        register_source=register_source,
    )

    with pytest.raises(EconomicRefreshUnavailableError):
        registration.register(make_refresh_api_request())

    assert progress.get_active() is None

    assert progress.get_latest() is None

    provider.fetch.assert_not_called()


def test_concurrent_api_refresh_registration(
    isolated_engine,
):
    """Isang operation lamang ang ma-register ng concurrent clients."""

    (
        _,
        provider,
        registration,
        progress,
    ) = make_refresh_api_services(isolated_engine)

    barrier = Barrier(2)

    def register_worker():
        """Mag-register gamit ang independent application transaction."""

        barrier.wait(timeout=5)

        return registration.register(make_refresh_api_request())

    with ThreadPoolExecutor(max_workers=2) as executor:
        first_future = executor.submit(register_worker)

        second_future = executor.submit(register_worker)

        first = first_future.result(timeout=15)

        second = second_future.result(timeout=15)

    assert first.operation_id == second.operation_id

    assert sorted(
        [
            first.created,
            second.created,
        ]
    ) == [False, True]

    assert first.unit_ids == second.unit_ids

    active = progress.get_active()

    assert active.progress.total == 3

    provider.fetch.assert_not_called()


def test_refresh_progress_partial_result_and_safe_diagnostics(
    isolated_engine,
):
    """Ibalik ang persisted accounting nang walang raw error exposure."""

    operation_id = seed_operation(
        isolated_engine,
        capability="news",
    )

    context = claim_and_start(
        isolated_engine,
        worker_id="progress-test-worker",
    )

    def write_records(writer):
        """Mag-persist ng synthetic news evidence."""

        _, created = writer.append_news(
            make_article(),
            article_key="progress-test-article",
        )

        assert created is True

        return ImportOutcomeCounts(
            received_count=1,
            inserted_count=1,
        )

    with transaction(isolated_engine) as session:
        EconomicImportPersistenceService(session).persist_and_finish(
            context=context,
            write_records=write_records,
            status="partial",
            failure_code="partial_coverage",
            error_message="synthetic-private-debug-information",
        )

        EconomicRefreshLifecycleRepository(session).settle_owned(
            operation_id=context.operation_id,
            worker_id=context.worker_id,
            lease_token=context.lease_token,
        )

    factory = sessionmaker(
        bind=isolated_engine,
        autoflush=False,
        expire_on_commit=False,
    )

    service = EconomicRefreshProgressService(factory)

    result = service.get_status(operation_id)

    assert result.status == "partial"

    assert result.progress.total == 1

    assert result.progress.partial == 1

    assert result.progress.progress_percentage == 100

    assert result.counts.received_count == 1

    assert result.counts.persisted_count == 1

    attempt = result.units[0].attempts[0]

    assert attempt.failure_code == "partial_coverage"

    assert attempt.has_diagnostic is True

    assert attempt.message == "The provider returned incomplete coverage."

    payload = result.model_dump_json()

    assert "synthetic-private-debug-information" not in payload

    assert "lease_token" not in payload

    assert "execution_token" not in payload

    assert service.get_active() is None

    latest = service.get_latest()

    assert latest.operation_id == operation_id


def test_refresh_progress_retry_wait(
    isolated_engine,
):
    """Ipakita ang persisted retry schedule at unfinished progress."""

    operation_id = seed_operation(
        isolated_engine,
        capability="news",
    )

    context = claim_and_start(
        isolated_engine,
        worker_id="retry-progress-worker",
    )

    with transaction(isolated_engine) as session:
        EconomicRefreshUnitRepository(session).finish_attempt(
            operation_id=context.operation_id,
            unit_id=context.unit_id,
            attempt_id=context.attempt_id,
            worker_id=context.worker_id,
            lease_token=context.lease_token,
            execution_token=context.execution_token,
            status="failed",
            counts=ImportOutcomeCounts(),
            failure_code="provider_timeout",
            error_message="Synthetic provider timeout.",
            retry_delay_seconds=30,
        )

        EconomicRefreshLifecycleRepository(session).settle_owned(
            operation_id=context.operation_id,
            worker_id=context.worker_id,
            lease_token=context.lease_token,
        )

    factory = sessionmaker(
        bind=isolated_engine,
        autoflush=False,
        expire_on_commit=False,
    )

    service = EconomicRefreshProgressService(factory)

    result = service.get_active()

    assert result is not None

    assert result.operation_id == operation_id

    assert result.status == "retry_wait"

    assert result.progress.retry_wait == 1

    assert result.progress.progress_percentage == 0

    unit = result.units[0]

    assert unit.next_retry_at is not None

    assert unit.attempts[0].status == "failed"

    assert unit.attempts[0].failure_code == "provider_timeout"


def test_refresh_progress_missing_operation(
    isolated_engine,
):
    """Normal ang empty queue at explicit missing-operation error."""

    factory = sessionmaker(
        bind=isolated_engine,
        autoflush=False,
        expire_on_commit=False,
    )

    service = EconomicRefreshProgressService(factory)

    assert service.get_active() is None

    assert service.get_latest() is None

    with pytest.raises(EconomicRefreshOperationNotFoundError):
        service.get_status(9_223_372_036_854_775_807)


# ============================================================
# Economic Context API Integration Tests
# ============================================================


ECONOMIC_API_URL = "/api/v1/economic-context"

API_EVENT_KEY = "synthetic-api-fed-rate-decision"

API_EVENT_DATE = date(2026, 2, 5)

API_RELEASE_TIME = datetime(
    2026,
    2,
    5,
    15,
    0,
    tzinfo=UTC,
)

API_REFRESH_PAYLOAD = {
    "requested_start": START.isoformat(),
    "requested_end": END.isoformat(),
}

API_DATE_FILTERS = {
    "start_date": "2026-02-01",
    "end_date": "2026-02-11",
}


def make_api_test_provenance(
    *,
    retrieved_at: datetime,
    published: bool = True,
) -> EconomicProvenance:
    """Gumawa ng synthetic source provenance para sa integration tests."""

    published_at = (
        EconomicTimestamp(
            value=API_RELEASE_TIME,
            precision=TimestampPrecision.MINUTE,
        )
        if published
        else EconomicTimestamp()
    )

    return EconomicProvenance(
        provider_code="federal_reserve",
        publisher="Synthetic Test Publisher",
        source_url="https://example.com/synthetic-economic-release",
        retrieved_at=retrieved_at,
        published_at=published_at,
    )


def make_api_test_event(
    *,
    released: bool,
) -> EconomicEventContract:
    """Gumawa ng scheduled o released version ng parehong test event."""

    if released:
        retrieved_at = API_RELEASE_TIME + timedelta(hours=1)

        released_at = EconomicTimestamp(
            value=API_RELEASE_TIME,
            precision=TimestampPrecision.MINUTE,
        )

        status = EconomicEventStatus.RELEASED

    else:
        retrieved_at = START + timedelta(days=1)

        released_at = EconomicTimestamp()

        status = EconomicEventStatus.SCHEDULED

    return EconomicEventContract(
        event_key=API_EVENT_KEY,
        country=EconomicCountry.US,
        event_type=EconomicEventType.FED_RATE_DECISION,
        title="Synthetic Federal Reserve Rate Decision",
        status=status,
        reference_period=None,
        scheduled_at=EconomicTimestamp(
            value=API_EVENT_DATE,
            precision=TimestampPrecision.DATE_ONLY,
        ),
        released_at=released_at,
        provenance=make_api_test_provenance(
            retrieved_at=retrieved_at,
            published=released,
        ),
    )


def make_api_test_observation(
    *,
    value: Decimal,
    retrieved_at: datetime,
) -> EconomicObservationContract:
    """Gumawa ng synthetic numerical observation na may provenance."""

    return EconomicObservationContract(
        event_key=API_EVENT_KEY,
        indicator=EconomicIndicator.FED_RATE_LOWER,
        value_type=EconomicValueType.ACTUAL,
        value=value,
        reference_period=None,
        provenance=make_api_test_provenance(
            retrieved_at=retrieved_at,
        ),
    )


def make_api_test_provider() -> Mock:
    """Gumawa ng fake provider na may tatlong supported capabilities."""

    provider = Mock()

    provider.code = "federal_reserve"

    provider.capabilities = frozenset(
        {
            EconomicProviderCapability.CALENDAR,
            EconomicProviderCapability.OBSERVATIONS,
            EconomicProviderCapability.NEWS,
        }
    )

    def fetch(
        request: EconomicProviderRequest,
    ) -> EconomicProviderBatch:
        """Magbalik ng deterministic test records ayon sa capability."""

        if request.capability == EconomicProviderCapability.CALENDAR:
            return EconomicProviderBatch(
                provider_code=provider.code,
                request=request,
                coverage=ProviderCoverage.COMPLETE,
                events=(
                    ProviderEventRecord(
                        data=make_api_test_event(released=False),
                        version_key="synthetic-scheduled-v1",
                    ),
                ),
            )

        if request.capability == EconomicProviderCapability.OBSERVATIONS:
            return EconomicProviderBatch(
                provider_code=provider.code,
                request=request,
                coverage=ProviderCoverage.COMPLETE,
                events=(
                    ProviderEventRecord(
                        data=make_api_test_event(released=True),
                        version_key="synthetic-released-v2",
                    ),
                ),
                observations=(
                    ProviderObservationRecord(
                        data=make_api_test_observation(
                            value=Decimal("2.50"),
                            retrieved_at=(API_RELEASE_TIME + timedelta(hours=1)),
                        ),
                        version_key="synthetic-observation-v1",
                    ),
                    ProviderObservationRecord(
                        data=make_api_test_observation(
                            value=Decimal("2.75"),
                            retrieved_at=(API_RELEASE_TIME + timedelta(days=1)),
                        ),
                        version_key="synthetic-observation-v2",
                    ),
                ),
            )

        if request.capability == EconomicProviderCapability.NEWS:
            article = EconomicNewsArticleContract(
                headline="Synthetic Monetary Policy Announcement",
                description="Test fixture only. Not real economic news.",
                category=EconomicNewsCategory.MONETARY_POLICY,
                provenance=make_api_test_provenance(
                    retrieved_at=(API_RELEASE_TIME + timedelta(hours=2)),
                ),
            )

            return EconomicProviderBatch(
                provider_code=provider.code,
                request=request,
                coverage=ProviderCoverage.COMPLETE,
                articles=(
                    ProviderNewsRecord(
                        data=article,
                        article_key="synthetic-api-news",
                    ),
                ),
            )

        raise AssertionError("Unexpected provider capability.")

    provider.fetch.side_effect = fetch

    return provider


@pytest.fixture
def economic_api_context(
    isolated_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[
    tuple[
        TestClient,
        sessionmaker[Session],
        Mock,
        EconomicProviderRegistry,
    ]
]:
    """Ihanda ang real API at isolated database na may fake provider."""

    factory = sessionmaker(
        bind=isolated_engine,
        autoflush=False,
        expire_on_commit=False,
    )

    provider = make_api_test_provider()

    registry = EconomicProviderRegistry([provider])

    # I-register at i-activate ang test provider sa isolated schema.
    with factory.begin() as session:
        initialization = EconomicSourceInitializationService(
            session,
            registry,
        )

        initialization.initialize()

        initialization.set_source_active(
            "federal_reserve",
            is_active=True,
        )

    # Palitan lamang ang database at provider dependencies.
    # Real pa rin ang routes, services, at repositories.

    monkeypatch.setitem(
        app.dependency_overrides,
        get_session_factory,
        lambda: factory,
    )

    monkeypatch.setitem(
        app.dependency_overrides,
        get_economic_provider_registry,
        lambda: registry,
    )

    with TestClient(app) as client:
        yield (
            client,
            factory,
            provider,
            registry,
        )


def test_economic_api_refresh_to_research(
    economic_api_context,
):
    """I-test ang buong API, worker, persistence at retrieval lifecycle."""

    client, factory, provider, registry = economic_api_context

    # ========================================================
    # 1. Initial empty state
    # ========================================================

    active = client.get(
        f"{ECONOMIC_API_URL}/refresh-operations/active",
    )

    assert active.status_code == 200
    assert active.json() is None

    latest = client.get(
        f"{ECONOMIC_API_URL}/refresh-operations/latest",
    )

    assert latest.status_code == 200
    assert latest.json() is None

    # ========================================================
    # 2. Register a new refresh operation
    # ========================================================

    registered = client.post(
        f"{ECONOMIC_API_URL}/refresh-operations",
        json=API_REFRESH_PAYLOAD,
    )

    assert registered.status_code == 201, registered.text

    registration = registered.json()

    operation_id = registration["operation_id"]

    assert registration["created"] is True
    assert registration["status"] == "pending"
    assert len(registration["unit_ids"]) == 3

    # Hindi dapat direktang tumawag sa provider ang API.
    provider.fetch.assert_not_called()

    # ========================================================
    # 3. Duplicate registration must reuse the operation
    # ========================================================

    reused = client.post(
        f"{ECONOMIC_API_URL}/refresh-operations",
        json=API_REFRESH_PAYLOAD,
    )

    assert reused.status_code == 200

    assert reused.json()["operation_id"] == operation_id
    assert reused.json()["created"] is False

    assert reused.json()["unit_ids"] == registration["unit_ids"]

    # ========================================================
    # 4. Reject conflicting active refresh
    # ========================================================

    conflicting = client.post(
        f"{ECONOMIC_API_URL}/refresh-operations",
        json={
            "requested_start": (START + timedelta(days=1)).isoformat(),
            "requested_end": END.isoformat(),
        },
    )

    assert conflicting.status_code == 409

    # Isang operation lamang ang dapat nasa database.
    with factory() as session:
        operation_count = session.scalar(
            select(func.count()).select_from(EconomicRefreshOperation)
        )

        unit_count = session.scalar(
            select(func.count()).select_from(EconomicRefreshUnit)
        )

        assert operation_count == 1
        assert unit_count == 3

    # ========================================================
    # 5. Retrieve pending progress
    # ========================================================

    pending = client.get(
        f"{ECONOMIC_API_URL}/refresh-operations/{operation_id}",
    )

    assert pending.status_code == 200

    pending_payload = pending.json()

    assert pending_payload["status"] == "pending"
    assert pending_payload["progress"]["total"] == 3
    assert pending_payload["progress"]["pending"] == 3

    assert pending_payload["counts"]["received_count"] == 0

    provider.fetch.assert_not_called()

    # ========================================================
    # 6. Execute the real ingestion worker
    # ========================================================

    execution_service = EconomicIngestionExecutionService(
        factory,
        registry,
    )

    worker = EconomicIngestionWorker(
        factory,
        execution_service,
    )

    result = worker.run_once()

    assert result is not None
    assert result.operation_id == operation_id
    assert result.status == "completed"

    # Isang fetch para sa bawat capability.
    assert provider.fetch.call_count == 3

    # ========================================================
    # 7. Retrieve completed operation
    # ========================================================

    completed = client.get(
        f"{ECONOMIC_API_URL}/refresh-operations/{operation_id}",
    )

    assert completed.status_code == 200

    completed_payload = completed.json()

    assert completed_payload["status"] == "completed"

    assert completed_payload["progress"]["total"] == 3
    assert completed_payload["progress"]["completed"] == 3

    # Tatlong bagong records at dalawang revisions.
    counts = completed_payload["counts"]

    assert counts["received_count"] == 5
    assert counts["inserted_count"] == 3
    assert counts["revision_count"] == 2
    assert counts["duplicate_count"] == 0
    assert counts["rejected_count"] == 0
    assert counts["conflict_count"] == 0

    assert all(unit["status"] == "completed" for unit in completed_payload["units"])

    assert "lease_token" not in completed.text
    assert "execution_token" not in completed.text
    assert "worker_id" not in completed.text

    # ========================================================
    # 8. Validate active and latest endpoints
    # ========================================================

    active = client.get(
        f"{ECONOMIC_API_URL}/refresh-operations/active",
    )

    assert active.status_code == 200
    assert active.json() is None

    latest = client.get(
        f"{ECONOMIC_API_URL}/refresh-operations/latest",
    )

    assert latest.status_code == 200

    assert latest.json()["operation_id"] == operation_id
    assert latest.json()["status"] == "completed"

    # ========================================================
    # 9. Retrieve the economic calendar
    # ========================================================

    events = client.get(
        f"{ECONOMIC_API_URL}/events",
        params={
            **API_DATE_FILTERS,
            "provider_code": "federal_reserve",
            "event_type": "fed_rate_decision",
            "status": "released",
        },
    )

    assert events.status_code == 200, events.text

    event_items = events.json()["items"]

    assert len(event_items) == 1

    event = event_items[0]

    event_id = event["event_id"]

    assert event["event_key"] == API_EVENT_KEY
    assert event["status"] == "released"

    # Dapat mapanatili ang original date-only schedule.
    assert event["scheduled"]["precision"] == "date_only"
    assert event["scheduled"]["date"] == "2026-02-05"
    assert event["scheduled"]["at"] is None

    assert event["released"]["precision"] == "minute"

    # Hindi dapat bumalik ang lumang scheduled version.
    scheduled_events = client.get(
        f"{ECONOMIC_API_URL}/events",
        params={
            **API_DATE_FILTERS,
            "status": "scheduled",
        },
    )

    assert scheduled_events.status_code == 200
    assert scheduled_events.json()["items"] == []

    # ========================================================
    # 10. Retrieve event details and latest observation
    # ========================================================

    detail = client.get(
        f"{ECONOMIC_API_URL}/events/{event_id}",
        params={
            "provider_code": "federal_reserve",
        },
    )

    assert detail.status_code == 200, detail.text

    detail_payload = detail.json()

    assert detail_payload["event_id"] == event_id
    assert len(detail_payload["observations"]) == 1

    observation_group = detail_payload["observations"][0]

    actual = observation_group["actual"]

    assert actual is not None

    # Decimal values must remain strings in the API.
    assert isinstance(actual["value"], str)

    assert Decimal(actual["value"]) == Decimal("2.75")

    # Huwag gumawa ng missing forecast o previous values.
    assert observation_group["forecast"] is None
    assert observation_group["previous"] is None

    observation_id = actual["observation_id"]

    # ========================================================
    # 11. Retrieve historical event versions
    # ========================================================

    first_page = client.get(
        f"{ECONOMIC_API_URL}/events/{event_id}/versions",
        params={
            "limit": 1,
            "offset": 0,
        },
    )

    assert first_page.status_code == 200

    first_payload = first_page.json()

    assert len(first_payload["items"]) == 1

    assert first_payload["pagination"]["has_more"] is True

    assert first_payload["items"][0]["status"] == "released"

    second_page = client.get(
        f"{ECONOMIC_API_URL}/events/{event_id}/versions",
        params={
            "limit": 1,
            "offset": 1,
        },
    )

    assert second_page.status_code == 200

    second_payload = second_page.json()

    assert second_payload["items"][0]["status"] == "scheduled"

    assert second_payload["pagination"]["has_more"] is False

    # ========================================================
    # 12. Retrieve numerical revision history
    # ========================================================

    revisions = client.get(
        (f"{ECONOMIC_API_URL}/observations/{observation_id}/versions"),
    )

    assert revisions.status_code == 200, revisions.text

    revision_items = revisions.json()["items"]

    assert len(revision_items) == 2

    # Latest retrieved revision muna, hindi original value.
    assert [Decimal(item["value"]) for item in revision_items] == [
        Decimal("2.75"),
        Decimal("2.50"),
    ]

    # ========================================================
    # 13. Retrieve economic news
    # ========================================================

    news = client.get(
        f"{ECONOMIC_API_URL}/news",
        params={
            **API_DATE_FILTERS,
            "category": "monetary_policy",
        },
    )

    assert news.status_code == 200, news.text

    articles = news.json()["items"]

    assert len(articles) == 1

    article = articles[0]

    assert article["headline"] == ("Synthetic Monetary Policy Announcement")

    assert article["provenance"]["provider_code"] == ("federal_reserve")

    assert article["provenance"]["source_url"] == (
        "https://example.com/synthetic-economic-release"
    )

    # ========================================================
    # 14. Check provider availability and freshness history
    # ========================================================

    sources = client.get(
        f"{ECONOMIC_API_URL}/sources",
    )

    assert sources.status_code == 200

    source = next(
        item
        for item in sources.json()["sources"]
        if item["provider_code"] == "federal_reserve"
    )

    assert source["configured"] is True
    assert source["registered"] is True
    assert source["available"] is True

    freshness = source["freshness"]

    assert {item["capability"] for item in freshness} == {
        "calendar",
        "observations",
        "news",
    }

    assert all(item["last_attempt_at"] is not None for item in freshness)

    assert all(item["last_result_at"] is not None for item in freshness)

    # ========================================================
    # 15. Historical records remain readable after deactivation
    # ========================================================

    with factory.begin() as session:
        initialization = EconomicSourceInitializationService(
            session,
            registry,
        )

        initialization.set_source_active(
            "federal_reserve",
            is_active=False,
        )

    historical = client.get(
        f"{ECONOMIC_API_URL}/events/{event_id}",
    )

    assert historical.status_code == 200

    assert historical.json()["event_id"] == event_id

    sources = client.get(
        f"{ECONOMIC_API_URL}/sources",
    )

    disabled_source = next(
        item
        for item in sources.json()["sources"]
        if item["provider_code"] == "federal_reserve"
    )

    assert disabled_source["available"] is False

    # Walang additional provider calls mula sa read-only endpoints.
    assert provider.fetch.call_count == 3


def test_economic_api_unavailable_provider_rolls_back(
    economic_api_context,
):
    """Tiyaking walang orphan operation kapag unavailable ang provider."""

    client, factory, provider, registry = economic_api_context

    # I-deactivate ang nag-iisang configured provider.
    with factory.begin() as session:
        initialization = EconomicSourceInitializationService(
            session,
            registry,
        )

        initialization.set_source_active(
            "federal_reserve",
            is_active=False,
        )

    response = client.post(
        f"{ECONOMIC_API_URL}/refresh-operations",
        json=API_REFRESH_PAYLOAD,
    )

    assert response.status_code == 503, response.text

    # Tiyaking rolled back ang incomplete operation.
    with factory() as session:
        operation_count = session.scalar(
            select(func.count()).select_from(EconomicRefreshOperation)
        )

        unit_count = session.scalar(
            select(func.count()).select_from(EconomicRefreshUnit)
        )

        attempt_count = session.scalar(
            select(func.count()).select_from(EconomicImportAttempt)
        )

        assert operation_count == 0
        assert unit_count == 0
        assert attempt_count == 0

    active = client.get(
        f"{ECONOMIC_API_URL}/refresh-operations/active",
    )

    assert active.status_code == 200
    assert active.json() is None

    latest = client.get(
        f"{ECONOMIC_API_URL}/refresh-operations/latest",
    )

    assert latest.status_code == 200
    assert latest.json() is None

    provider.fetch.assert_not_called()
