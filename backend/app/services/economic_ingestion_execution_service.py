"""Coordinate economic refresh execution."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.economic_context.exceptions import (
    EconomicContextError,
    EconomicRefreshOwnershipError,
    InvalidEconomicContractError,
)
from app.economic_context.provider_contracts import (
    EconomicProviderBatch,
    EconomicProviderCapability,
    EconomicProviderRequest,
)
from app.economic_context.provider_registry import (
    EconomicProviderRegistry,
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
from app.services.economic_batch_persistence_service import (
    EconomicBatchPersistenceService,
)
from app.services.economic_import_failure_service import (
    EconomicImportFailureService,
)
from app.services.economic_import_persistence_service import (
    EconomicExecutionContext,
)
from app.services.economic_lease_heartbeat import (
    maintain_economic_lease,
)
from app.services.economic_source_initialization_service import (
    EconomicSourceInitializationService,
)


@dataclass(frozen=True, slots=True)
class OwnedEconomicOperation:
    """Naglalaman ng kasalukuyang worker ownership."""

    operation_id: int
    worker_id: str
    lease_token: UUID


@dataclass(frozen=True, slots=True)
class EconomicExecutionWork:
    """Naglalaman ng impormasyon para sa isang import attempt."""

    context: EconomicExecutionContext
    provider_code: str
    request: EconomicProviderRequest


@dataclass(frozen=True, slots=True)
class EconomicRefreshExecutionResult:
    """Naglalaman ng resulta pagkatapos ng execution cycle."""

    operation_id: int
    status: str


class EconomicIngestionExecutionService:
    """Namamahala sa buong economic ingestion execution."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        registry: EconomicProviderRegistry,
        *,
        heartbeat_interval_seconds: float = 30.0,
    ) -> None:
        """Ihanda ang sessions, providers at heartbeat configuration."""

        if not 0 < heartbeat_interval_seconds <= 30:
            raise InvalidEconomicContractError("Invalid economic heartbeat interval.")

        self._session_factory = session_factory

        self._registry = registry

        self._heartbeat_interval_seconds = heartbeat_interval_seconds

    def _claim_next(
        self,
        *,
        worker_id: str,
        lease_seconds: int,
    ) -> OwnedEconomicOperation | None:
        """Kunin at i-commit ang susunod na eligible operation."""

        with self._session_factory.begin() as session:
            repository = EconomicRefreshOperationRepository(session)

            operation = repository.claim_next(
                worker_id=worker_id,
                lease_seconds=lease_seconds,
            )

            if operation is None:
                return None

            if operation.worker_id is None or operation.lease_token is None:
                raise EconomicRefreshOwnershipError(
                    "Claimed operation has invalid ownership."
                )

            return OwnedEconomicOperation(
                operation_id=operation.id,
                worker_id=operation.worker_id,
                lease_token=operation.lease_token,
            )

    def _renew_lease(
        self,
        session: Session,
        *,
        ownership: OwnedEconomicOperation,
        lease_seconds: int,
    ) -> None:
        """Palawigin ang lease gamit ang database clock."""

        EconomicRefreshOperationRepository(session).renew_lease(
            operation_id=ownership.operation_id,
            worker_id=ownership.worker_id,
            lease_token=ownership.lease_token,
            lease_seconds=lease_seconds,
        )

    def _renew_fetch_lease(
        self,
        *,
        ownership: OwnedEconomicOperation,
        lease_seconds: int,
    ) -> None:
        """Mag-renew gamit ang hiwalay na heartbeat session."""

        with self._session_factory.begin() as session:
            # Limitahan ang paghihintay sa PostgreSQL locks.
            session.execute(text("SET LOCAL lock_timeout = '3s'"))

            session.execute(text("SET LOCAL statement_timeout = '5s'"))

            self._renew_lease(
                session,
                ownership=ownership,
                lease_seconds=lease_seconds,
            )

    def _start_next(
        self,
        *,
        ownership: OwnedEconomicOperation,
        lease_seconds: int,
    ) -> EconomicExecutionWork | None:
        """Simulan at i-commit ang susunod na import attempt."""

        with self._session_factory.begin() as session:
            self._renew_lease(
                session,
                ownership=ownership,
                lease_seconds=lease_seconds,
            )

            repository = EconomicRefreshUnitRepository(session)

            result = repository.start_next(
                operation_id=ownership.operation_id,
                worker_id=ownership.worker_id,
                lease_token=ownership.lease_token,
            )

            if result is None:
                return None

            unit, attempt = result

            context = EconomicExecutionContext(
                operation_id=ownership.operation_id,
                unit_id=unit.id,
                attempt_id=attempt.id,
                worker_id=ownership.worker_id,
                lease_token=ownership.lease_token,
                execution_token=attempt.execution_token,
            )

            request = EconomicProviderRequest(
                capability=EconomicProviderCapability(unit.capability),
                requested_start=unit.requested_start,
                requested_end=unit.requested_end,
            )

            # Scalar values lamang ang inilalabas sa session.
            return EconomicExecutionWork(
                context=context,
                provider_code=unit.source.code,
                request=request,
            )

    def _fetch_batch(
        self,
        *,
        ownership: OwnedEconomicOperation,
        work: EconomicExecutionWork,
        lease_seconds: int,
    ) -> EconomicProviderBatch:
        """Kumuha ng provider data habang pinapanatili ang lease."""

        with self._session_factory.begin() as session:
            self._renew_lease(
                session,
                ownership=ownership,
                lease_seconds=lease_seconds,
            )

            EconomicRefreshUnitRepository(session).require_running_attempt(
                operation_id=work.context.operation_id,
                unit_id=work.context.unit_id,
                attempt_id=work.context.attempt_id,
                worker_id=work.context.worker_id,
                lease_token=work.context.lease_token,
                execution_token=work.context.execution_token,
            )

            # Tiyaking available pa ang provider.
            EconomicSourceInitializationService(
                session,
                self._registry,
            ).require_available_source(work.provider_code)

            provider = self._registry.resolve(
                work.provider_code,
                work.request.capability,
            )

        def renew_heartbeat() -> None:
            """Palawigin ang lease mula sa heartbeat thread."""

            self._renew_fetch_lease(
                ownership=ownership,
                lease_seconds=lease_seconds,
            )

        # Gumamit ng mas maikling interval para sa maikling leases.
        heartbeat_interval = min(
            self._heartbeat_interval_seconds,
            lease_seconds / 3,
        )

        # Walang open main DB transaction habang nagfe-fetch.
        with maintain_economic_lease(
            renew_heartbeat,
            interval_seconds=heartbeat_interval,
        ):
            batch = provider.fetch(work.request)

        # Tapos na ang heartbeat bago gamitin ang provider result.
        if not isinstance(batch, EconomicProviderBatch):
            raise InvalidEconomicContractError(
                "Provider returned an invalid economic batch."
            )

        return batch

    def _record_failure(
        self,
        *,
        ownership: OwnedEconomicOperation,
        work: EconomicExecutionWork,
        error: Exception,
        lease_seconds: int,
    ) -> None:
        """I-save ang failure at kaukulang retry decision."""

        with self._session_factory.begin() as session:
            self._renew_lease(
                session,
                ownership=ownership,
                lease_seconds=lease_seconds,
            )

            EconomicImportFailureService(session).record_failure(
                context=work.context,
                error=error,
            )

    def _persist_batch(
        self,
        *,
        ownership: OwnedEconomicOperation,
        work: EconomicExecutionWork,
        batch: EconomicProviderBatch,
        lease_seconds: int,
    ) -> None:
        """I-save ang economic batch sa protected transaction."""

        with self._session_factory.begin() as session:
            self._renew_lease(
                session,
                ownership=ownership,
                lease_seconds=lease_seconds,
            )

            EconomicBatchPersistenceService(session).persist(
                context=work.context,
                batch=batch,
            )

    def _execute_unit(
        self,
        *,
        ownership: OwnedEconomicOperation,
        work: EconomicExecutionWork,
        lease_seconds: int,
    ) -> None:
        """I-execute ang isang unit at i-save ang outcome nito."""

        try:
            batch = self._fetch_batch(
                ownership=ownership,
                work=work,
                lease_seconds=lease_seconds,
            )

        except (
            EconomicRefreshOwnershipError,
            SQLAlchemyError,
        ):
            # Hindi ordinaryong provider failure ang DB o lease loss.
            raise

        except Exception as error:
            self._record_failure(
                ownership=ownership,
                work=work,
                error=error,
                lease_seconds=lease_seconds,
            )

            return

        try:
            self._persist_batch(
                ownership=ownership,
                work=work,
                batch=batch,
                lease_seconds=lease_seconds,
            )

        except EconomicRefreshOwnershipError:
            # Bawal magsulat kapag wala nang valid ownership.
            raise

        except EconomicContextError as error:
            # Rolled back na ang persistence transaction.
            self._record_failure(
                ownership=ownership,
                work=work,
                error=error,
                lease_seconds=lease_seconds,
            )

    def _settle_operation(
        self,
        *,
        ownership: OwnedEconomicOperation,
        lease_seconds: int,
    ) -> EconomicRefreshExecutionResult:
        """Tukuyin ang next state ng refresh operation."""

        with self._session_factory.begin() as session:
            self._renew_lease(
                session,
                ownership=ownership,
                lease_seconds=lease_seconds,
            )

            operation = EconomicRefreshLifecycleRepository(session).settle_owned(
                operation_id=ownership.operation_id,
                worker_id=ownership.worker_id,
                lease_token=ownership.lease_token,
            )

            return EconomicRefreshExecutionResult(
                operation_id=operation.id,
                status=operation.status,
            )

    def execute_next(
        self,
        *,
        worker_id: str,
        lease_seconds: int = 120,
    ) -> EconomicRefreshExecutionResult | None:
        """Kunin at i-execute ang isang eligible refresh operation."""

        ownership = self._claim_next(
            worker_id=worker_id,
            lease_seconds=lease_seconds,
        )

        if ownership is None:
            return None

        while True:
            work = self._start_next(
                ownership=ownership,
                lease_seconds=lease_seconds,
            )

            if work is not None:
                self._execute_unit(
                    ownership=ownership,
                    work=work,
                    lease_seconds=lease_seconds,
                )

            result = self._settle_operation(
                ownership=ownership,
                lease_seconds=lease_seconds,
            )

            # Tapos na o kailangang maghintay ng scheduled retry.
            if result.status != "running":
                return result
