from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.market_data.exceptions import (
    HistoricalDownloaderBusyError,
    HistoricalExecutionCoordinationError,
    HistoricalExecutionOwnershipError,
)
from app.repositories.historical_ingestion_operation_repository import (
    HistoricalIngestionOperationRepository,
)

# Reserve a stable PostgreSQL advisory lock namespace for MarketLens.
_HISTORICAL_LOCK_NAMESPACE = 731942
_HISTORICAL_LOCK_RESOURCE = 1

_DEFAULT_LEASE_SECONDS = 120


@dataclass(frozen=True)
class HistoricalExecutionOwnership:
    """Represent the identity of an authorized historical executor."""

    operation_id: int
    execution_token: UUID


class HistoricalExecutionCoordinator:
    """Coordinate historical downloader exclusivity and operation leases."""

    def __init__(
        self,
        engine: Engine,
        session_factory: sessionmaker[Session],
    ) -> None:
        """Initialize global locking and transactional persistence dependencies."""

        self._engine = engine
        self._session_factory = session_factory

    @contextmanager
    def acquire_global_lock(self) -> Iterator[Connection]:
        """Hold an exclusive historical downloader advisory lock."""

        connection = self._engine.connect()

        try:
            # Avoid keeping a database transaction open during downloads.
            connection = connection.execution_options(isolation_level="AUTOCOMMIT")

            acquired = connection.scalar(
                text("SELECT pg_try_advisory_lock(:namespace, :resource)"),
                {
                    "namespace": _HISTORICAL_LOCK_NAMESPACE,
                    "resource": _HISTORICAL_LOCK_RESOURCE,
                },
            )

            # PostgreSQL returns immediately when the lock is unavailable.
            if acquired is not True:
                raise HistoricalDownloaderBusyError(
                    "Another historical downloader is already running"
                )

            yield connection

        finally:
            # Discard the physical connection instead of returning a
            # potentially lock-holding connection to the pool.
            try:
                connection.invalidate()
            finally:
                connection.close()

    def verify_global_lock(
        self,
        connection: Connection,
    ) -> None:
        """Confirm that the dedicated connection still holds the lock."""

        # Never allow an invalidated connection to silently reconnect.
        if connection.closed or connection.invalidated:
            raise HistoricalExecutionCoordinationError(
                "Historical downloader lock connection is unavailable"
            )

        try:
            # Verify ownership using PostgreSQL's lock catalog.
            held = connection.scalar(
                text(
                    """
                    SELECT EXISTS (
                        SELECT 1
                        FROM pg_locks
                        WHERE locktype = 'advisory'
                          AND pid = pg_backend_pid()
                          AND database = (
                              SELECT oid
                              FROM pg_database
                              WHERE datname = current_database()
                          )
                          AND classid = :namespace
                          AND objid = :resource
                          AND objsubid = 2
                          AND mode = 'ExclusiveLock'
                          AND granted
                    )
                    """
                ),
                {
                    "namespace": _HISTORICAL_LOCK_NAMESPACE,
                    "resource": _HISTORICAL_LOCK_RESOURCE,
                },
            )

        except SQLAlchemyError as error:
            raise HistoricalExecutionCoordinationError(
                "Could not verify the historical downloader lock"
            ) from error

        if held is not True:
            raise HistoricalExecutionCoordinationError(
                "Historical downloader lock is no longer held"
            )

    def acquire_operation(
        self,
        *,
        operation_id: int,
        lock_connection: Connection,
        lease_seconds: int = _DEFAULT_LEASE_SECONDS,
    ) -> HistoricalExecutionOwnership:
        """Acquire a fresh execution lease for a pending or paused operation."""

        # Confirm global downloader exclusivity before acquiring ownership.
        self.verify_global_lock(lock_connection)

        token = uuid4()

        with self._session_factory.begin() as session:
            self._configure_transaction_timeouts(session)

            repository = HistoricalIngestionOperationRepository(session)

            operation = repository.get_by_id_for_update(operation_id)

            if operation is None:
                raise HistoricalExecutionCoordinationError(
                    f"Historical operation {operation_id} does not exist"
                )

            # Reuse the repository's lifecycle and ownership validation.
            try:
                repository.mark_running(
                    operation,
                    execution_token=token,
                    lease_seconds=lease_seconds,
                )

            except ValueError as error:
                raise HistoricalExecutionOwnershipError(str(error)) from error

        # Confirm that global exclusivity survived ownership acquisition.
        self.verify_global_lock(lock_connection)

        return HistoricalExecutionOwnership(
            operation_id=operation_id,
            execution_token=token,
        )

    def recover_operation(
        self,
        *,
        operation_id: int,
        lock_connection: Connection,
        lease_seconds: int = _DEFAULT_LEASE_SECONDS,
    ) -> HistoricalExecutionOwnership:
        """Acquire replacement ownership of an expired running operation."""

        # Require global downloader exclusivity before recovery.
        self.verify_global_lock(lock_connection)

        # Generate a new fencing token for the recovery executor.
        token = uuid4()

        with self._session_factory.begin() as session:
            self._configure_transaction_timeouts(session)

            repository = HistoricalIngestionOperationRepository(session)

            try:
                # Replace ownership only when the previous lease expired.
                repository.recover_expired_operation(
                    operation_id=operation_id,
                    execution_token=token,
                    lease_seconds=lease_seconds,
                )

            except ValueError as error:
                raise HistoricalExecutionOwnershipError(str(error)) from error

            # Roll back takeover if downloader exclusivity was lost.
            self.verify_global_lock(lock_connection)

        # Confirm that global exclusivity survived the commit.
        self.verify_global_lock(lock_connection)

        return HistoricalExecutionOwnership(
            operation_id=operation_id,
            execution_token=token,
        )

    def renew_lease(
        self,
        *,
        ownership: HistoricalExecutionOwnership,
        lock_connection: Connection,
        lease_seconds: int = _DEFAULT_LEASE_SECONDS,
    ) -> None:
        """Renew the current executor's operation lease."""

        self.verify_global_lock(lock_connection)

        # Use an independent short-lived database transaction.
        with self._session_factory.begin() as session:
            self._configure_transaction_timeouts(session)

            repository = HistoricalIngestionOperationRepository(session)

            try:
                repository.renew_lease(
                    operation_id=ownership.operation_id,
                    execution_token=ownership.execution_token,
                    lease_seconds=lease_seconds,
                )

            except ValueError as error:
                raise HistoricalExecutionOwnershipError(str(error)) from error

        # Do not continue when global ownership has been lost.
        self.verify_global_lock(lock_connection)

    def verify_ownership(
        self,
        *,
        ownership: HistoricalExecutionOwnership,
        lock_connection: Connection,
    ) -> None:
        """Verify both global exclusivity and operation ownership."""

        self.verify_global_lock(lock_connection)

        with self._session_factory.begin() as session:
            self._configure_transaction_timeouts(session)

            repository = HistoricalIngestionOperationRepository(session)

            try:
                repository.require_owned_operation(
                    operation_id=ownership.operation_id,
                    execution_token=ownership.execution_token,
                )

            except ValueError as error:
                raise HistoricalExecutionOwnershipError(str(error)) from error

        self.verify_global_lock(lock_connection)

    @staticmethod
    def _configure_transaction_timeouts(
        session: Session,
    ) -> None:
        """Bound database statement and row-lock waiting times."""

        session.execute(text("SET LOCAL lock_timeout = '5s'"))

        session.execute(text("SET LOCAL statement_timeout = '10s'"))

    def get_lock_backend_pid(
        self,
        connection: Connection,
    ) -> int:
        """Identify the PostgreSQL session holding the global lock."""

        self.verify_global_lock(connection)

        pid = connection.scalar(text("SELECT pg_backend_pid()"))

        if not isinstance(pid, int):
            raise HistoricalExecutionCoordinationError(
                "Could not identify the global lock session"
            )

        return pid

    def renew_lease_from_worker(
        self,
        *,
        ownership: HistoricalExecutionOwnership,
        lock_backend_pid: int,
        lease_seconds: int = _DEFAULT_LEASE_SECONDS,
    ) -> None:
        """Renew ownership using a worker-owned database session."""

        with self._session_factory.begin() as session:
            self._configure_transaction_timeouts(session)

            # Inspect the advisory lock without using the main connection.
            lock_statement = text(
                """
                SELECT EXISTS (
                    SELECT 1
                    FROM pg_locks
                    WHERE locktype = 'advisory'
                      AND pid = :backend_pid
                      AND database = (
                          SELECT oid
                          FROM pg_database
                          WHERE datname = current_database()
                      )
                      AND classid = :namespace
                      AND objid = :resource
                      AND objsubid = 2
                      AND mode = 'ExclusiveLock'
                      AND granted
                )
                """
            )

            parameters = {
                "backend_pid": lock_backend_pid,
                "namespace": _HISTORICAL_LOCK_NAMESPACE,
                "resource": _HISTORICAL_LOCK_RESOURCE,
            }

            if session.scalar(lock_statement, parameters) is not True:
                raise HistoricalExecutionCoordinationError(
                    "Historical downloader lock is no longer held"
                )

            repository = HistoricalIngestionOperationRepository(session)

            # Renew only an active, unexpired execution token.
            try:
                repository.renew_lease(
                    operation_id=ownership.operation_id,
                    execution_token=ownership.execution_token,
                    lease_seconds=lease_seconds,
                )
            except ValueError as error:
                raise HistoricalExecutionOwnershipError(str(error)) from error

            # Roll back renewal if the global lock disappeared.
            if session.scalar(lock_statement, parameters) is not True:
                raise HistoricalExecutionCoordinationError(
                    "Historical downloader lock was lost during renewal"
                )
