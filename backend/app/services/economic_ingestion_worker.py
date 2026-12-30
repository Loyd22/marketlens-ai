"""Background worker for queued economic refresh operations."""

import logging
from threading import Event
from uuid import uuid4

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.database import get_session_factory
from app.economic_context.exceptions import (
    EconomicRefreshOwnershipError,
)
from app.economic_context.http_transport import (
    EconomicHttpTransport,
)
from app.economic_context.provider_factory import (
    create_economic_provider_registry,
)
from app.repositories.economic_refresh_lifecycle_repository import (
    EconomicRefreshLifecycleRepository,
)
from app.services.economic_ingestion_execution_service import (
    EconomicIngestionExecutionService,
    EconomicRefreshExecutionResult,
)
from app.services.economic_lease_heartbeat import (
    EconomicHeartbeatShutdownError,
)
from app.services.economic_source_initialization_service import (
    EconomicSourceInitializationService,
)

logger = logging.getLogger(__name__)


DEFAULT_POLL_INTERVAL_SECONDS = 2.0

DEFAULT_LEASE_SECONDS = 120

DEFAULT_RECOVERY_RETRY_SECONDS = 30


class EconomicIngestionWorker:
    """Nagpoproseso ng queued economic refresh operations."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        execution_service: EconomicIngestionExecutionService,
    ) -> None:
        """Ihanda ang worker identity at execution dependencies."""

        self._session_factory = session_factory

        self._execution_service = execution_service

        self._worker_id = f"economic-worker-{uuid4().hex}"

    @property
    def worker_id(self) -> str:
        """Ibalik ang unique identity ng worker process."""

        return self._worker_id

    def recover_expired_operation(
        self,
    ) -> int | None:
        """I-recover ang operation na nawalan ng valid lease."""

        with self._session_factory.begin() as session:
            repository = EconomicRefreshLifecycleRepository(session)

            operation = repository.recover_expired(
                retry_delay_seconds=(DEFAULT_RECOVERY_RETRY_SECONDS),
            )

            if operation is None:
                return None

            operation_id = operation.id
            status = operation.status

        # Mag-log lamang pagkatapos ng successful commit.
        logger.warning(
            "Recovered economic operation: id=%s status=%s",
            operation_id,
            status,
        )

        return operation_id

    def run_once(
        self,
    ) -> EconomicRefreshExecutionResult | None:
        """Mag-recover at mag-execute ng isang refresh cycle."""

        # Unahin ang abandoned operations.
        self.recover_expired_operation()

        result = self._execution_service.execute_next(
            worker_id=self._worker_id,
            lease_seconds=DEFAULT_LEASE_SECONDS,
        )

        if result is not None:
            logger.info(
                "Economic refresh cycle: id=%s status=%s",
                result.operation_id,
                result.status,
            )

        return result

    def run_forever(
        self,
        stop_event: Event,
    ) -> None:
        """Patuloy na maghanap ng queued operations."""

        logger.info(
            "Economic ingestion worker started: %s",
            self._worker_id,
        )

        try:
            while not stop_event.is_set():
                try:
                    self.run_once()

                except EconomicHeartbeatShutdownError:
                    # Bawal magpatuloy kung may heartbeat thread pa.
                    logger.error("Economic heartbeat could not stop safely.")

                    raise

                except EconomicRefreshOwnershipError:
                    # Hintayin ang valid recovery bago magpatuloy.
                    logger.warning("Economic worker ownership was lost.")

                except SQLAlchemyError as error:
                    # Huwag i-expose ang DB connection o query details.
                    logger.warning(
                        "Economic worker database error: %s",
                        type(error).__name__,
                    )

                # Interruptible polling; walang busy loop.
                stop_event.wait(DEFAULT_POLL_INTERVAL_SECONDS)

        finally:
            logger.info("Economic ingestion worker stopped.")


def main() -> None:
    """I-start ang standalone economic background worker."""

    logging.basicConfig(
        level=logging.INFO,
        format=("%(asctime)s %(levelname)s %(name)s: %(message)s"),
    )

    settings = get_settings()

    if settings.postgres_db == "marketlens_test":
        raise RuntimeError("Standalone worker must not use the test database.")

    session_factory = get_session_factory()

    stop_event = Event()

    with EconomicHttpTransport(settings) as transport:
        registry = create_economic_provider_registry(
            settings=settings,
            transport=transport,
        )

        # I-register ang official sources nang hindi nagre-reactivate.
        with session_factory.begin() as session:
            EconomicSourceInitializationService(
                session,
                registry,
            ).initialize()

        execution_service = EconomicIngestionExecutionService(
            session_factory,
            registry,
        )

        worker = EconomicIngestionWorker(
            session_factory,
            execution_service,
        )

        try:
            worker.run_forever(stop_event)

        except KeyboardInterrupt:
            # Payagan ang manual shutdown mula sa terminal.
            stop_event.set()

            logger.info("Economic worker shutdown requested.")


if __name__ == "__main__":
    main()
