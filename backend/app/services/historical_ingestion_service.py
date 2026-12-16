from datetime import timedelta
from random import random

from sqlalchemy import func, select, text
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session, sessionmaker

from app.market_data.contracts import (
    MarketDataRequest,
    QuoteType,
    Timeframe,
)
from app.market_data.exceptions import (
    ActiveHistoricalOperationConflictError,
    HistoricalExecutionCoordinationError,
    HistoricalExecutionOwnershipError,
    ImportLifecycleError,
)
from app.market_data.historical_ingestion_contracts import (
    HistoricalIngestionRequest,
    HistoricalOperationResult,
    HistoricalOperationStatus,
    HistoricalWindowStatus,
)
from app.market_data.historical_recovery_contracts import (
    HistoricalRecoveryResult,
)
from app.market_data.historical_retry_policy import (
    HistoricalRetryAction,
    HistoricalRetryPolicy,
)
from app.market_data.historical_window_planner import (
    HistoricalWindowPlanner,
)
from app.market_data.ingestion_contracts import (
    ImportStatus,
    IngestionExecutionContext,
    IngestionRequest,
    IngestionResult,
)
from app.market_data.provider import MarketDataProvider
from app.repositories.historical_ingestion_operation_repository import (
    HistoricalIngestionOperationRepository,
)
from app.repositories.historical_ingestion_progress_repository import (
    HistoricalIngestionProgressRepository,
    HistoricalOperationSnapshot,
)
from app.repositories.historical_ingestion_window_repository import (
    HistoricalIngestionWindowRepository,
)
from app.repositories.market_data_import_repository import (
    MarketDataImportRepository,
)
from app.repositories.market_data_source_repository import (
    MarketDataSourceRepository,
)
from app.services.historical_execution_coordinator import (
    HistoricalExecutionCoordinator,
    HistoricalExecutionOwnership,
)
from app.services.historical_execution_supervisor import (
    HistoricalExecutionSupervisor,
)
from app.services.historical_recovery_service import (
    HistoricalRecoveryService,
)
from app.services.market_data_identity_service import (
    MarketDataIdentityService,
)
from app.services.market_data_ingestion_service import (
    MarketDataIngestionService,
)


class HistoricalIngestionService:
    """Coordinate historical market data ingestion operations."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        provider: MarketDataProvider,
    ) -> None:
        """Initialize historical ingestion dependencies."""

        self._session_factory = session_factory
        self._provider = provider

    def register_operation(
        self,
        request: HistoricalIngestionRequest,
        *,
        prevent_active_overlap: bool = False,
    ) -> int:
        """Nagrerehistro ng operation at optional na pumipigil sa overlap."""

        if not isinstance(request, HistoricalIngestionRequest):
            raise TypeError("request must be a HistoricalIngestionRequest")

        # Binubuo muna ang download windows bago magbukas ng transaction.
        plans = HistoricalWindowPlanner.plan(request)

        with self._session_factory.begin() as session:
            # Kinukuha ang existing financial series identity.
            series_id = MarketDataIdentityService(session).resolve_series_id(
                request=request.market_request,
                provider_code=self._provider.provider_code,
            )

            operation_repository = HistoricalIngestionOperationRepository(session)

            window_repository = HistoricalIngestionWindowRepository(session)

            if prevent_active_overlap:
                # Sinisiguro ng database lock na isa-isa ang guarded
                # registrations, kahit sabay ang dalawang API requests.
                session.execute(
                    text("SELECT pg_advisory_xact_lock(:namespace, :resource)"),
                    {
                        "namespace": 731943,
                        "resource": 1,
                    },
                )

                # Sa loob ng parehong transaction ginagawa ang check.
                existing = operation_repository.find_overlapping_active_operation(
                    series_id=series_id,
                    timeframe=request.market_request.timeframe.value,
                    requested_start=request.market_request.start_time,
                    requested_end=request.market_request.end_time,
                )

                if existing is not None:
                    # Walang bagong operation na ise-save kapag may conflict.
                    raise ActiveHistoricalOperationConflictError(
                        "An overlapping historical operation is active"
                    )

            # Gumagawa ng pending operation sa database.
            operation = operation_repository.create(
                series_id=series_id,
                request=request,
            )

            # Sine-save ang lahat ng planned download windows.
            window_repository.register_plan(
                operation=operation,
                plans=plans,
            )

            operation_id = operation.id

        # Ibinabalik ang ID pagkatapos ng successful commit.
        return operation_id

    def get_snapshot(
        self,
        operation_id: int,
    ) -> HistoricalOperationSnapshot | None:
        """Retrieve database-derived historical operation progress."""

        with self._session_factory() as session:
            repository = HistoricalIngestionProgressRepository(session)

            return repository.get_snapshot(operation_id)

    def execute_operation(
        self,
        *,
        operation_id: int,
        coordinator: HistoricalExecutionCoordinator,
    ) -> HistoricalOperationResult:
        """Execute, resume or recover a registered historical operation."""

        # Require a valid persisted operation identifier.
        if (
            isinstance(operation_id, bool)
            or not isinstance(operation_id, int)
            or not 1 <= operation_id <= 9_223_372_036_854_775_807
        ):
            raise ValueError("Invalid historical operation ID")

        terminal_statuses = {
            HistoricalOperationStatus.COMPLETED,
            HistoricalOperationStatus.PARTIAL,
            HistoricalOperationStatus.FAILED,
        }

        # Return an existing terminal result without acquiring
        # downloader ownership unnecessarily.
        snapshot = self.get_snapshot(operation_id)

        if snapshot is None:
            raise ImportLifecycleError("Historical operation does not exist")

        if snapshot.status in terminal_statuses:
            return self._get_terminal_result(operation_id)

        # Serialize historical execution through the global lock.
        with coordinator.acquire_global_lock() as connection:
            # Reload persisted state after acquiring exclusivity.
            snapshot = self.get_snapshot(operation_id)

            if snapshot is None:
                raise ImportLifecycleError("Historical operation does not exist")

            # Another executor may have finalized the operation.
            if snapshot.status in terminal_statuses:
                return self._get_terminal_result(operation_id)

            if snapshot.status in (
                HistoricalOperationStatus.PENDING,
                HistoricalOperationStatus.PAUSED,
            ):
                # Normal execution or intentional resumption.
                ownership = coordinator.acquire_operation(
                    operation_id=operation_id,
                    lock_connection=connection,
                )

            elif snapshot.status is HistoricalOperationStatus.RUNNING:
                # Recovery is allowed only when the previous lease expired.
                ownership = coordinator.recover_operation(
                    operation_id=operation_id,
                    lock_connection=connection,
                )

                recovery_service = HistoricalRecoveryService(
                    session_factory=self._session_factory,
                    coordinator=coordinator,
                )

                # Reconcile interrupted durable state before execution.
                recovery_result = recovery_service.reconcile(
                    ownership=ownership,
                    lock_connection=connection,
                )

                # Do not fetch more data when recovery requires stopping.
                if recovery_result.requires_stop:
                    return self._finalize_recovered_stop(
                        ownership=ownership,
                        recovery_result=recovery_result,
                        coordinator=coordinator,
                        lock_connection=connection,
                    )

            else:
                raise ImportLifecycleError(
                    "Historical operation has an unsupported status"
                )

            # Reuse the supervised historical execution pipeline.
            return self._execute_registered_operation(
                coordinator=coordinator,
                ownership=ownership,
                lock_connection=connection,
            )

    def _get_terminal_result(
        self,
        operation_id: int,
    ) -> HistoricalOperationResult:
        """Retrieve a previously finalized historical operation."""

        with self._session_factory() as session:
            repository = HistoricalIngestionProgressRepository(session)

            result = repository.get_result(operation_id)

            # Require an existing terminal operation.
            if result is None or not result.is_terminal:
                raise ImportLifecycleError("Historical terminal result is unavailable")

            return result

    def _finalize_recovered_stop(
        self,
        *,
        ownership: HistoricalExecutionOwnership,
        recovery_result: HistoricalRecoveryResult,
        coordinator: HistoricalExecutionCoordinator,
        lock_connection: Connection,
    ) -> HistoricalOperationResult:
        """Apply a recovered fatal or exhausted operation outcome."""

        # Ensure the recovery result belongs to the owned operation.
        if recovery_result.operation_id != ownership.operation_id:
            raise ImportLifecycleError("Recovery result operation identity mismatch")

        coordinator.verify_ownership(
            ownership=ownership,
            lock_connection=lock_connection,
        )

        reason = recovery_result.error_message

        # Preserve fatal termination behavior.
        if recovery_result.retry_action is HistoricalRetryAction.FATAL:
            return self._finalize_operation(
                ownership=ownership,
                fatal_reason=(reason or "Fatal historical recovery failure"),
            )

        # Preserve retry exhaustion and operation pausing behavior.
        if recovery_result.retry_action is HistoricalRetryAction.EXHAUSTED:
            return self._finalize_operation(
                ownership=ownership,
                pause_reason=(f"Historical retry budget exhausted: {reason}"),
            )

        # Never continue after an unsupported recovery decision.
        raise HistoricalExecutionCoordinationError(
            "Historical recovery requires manual investigation"
        )

    def _select_next_window(
        self,
        ownership: HistoricalExecutionOwnership,
    ) -> IngestionRequest | None:
        """Construct the next pending request from durable operation state."""

        with self._session_factory.begin() as session:
            operation_repository = HistoricalIngestionOperationRepository(session)

            window_repository = HistoricalIngestionWindowRepository(session)

            # Validate ownership while holding the operation lock.
            try:
                operation = operation_repository.require_owned_operation(
                    operation_id=ownership.operation_id,
                    execution_token=ownership.execution_token,
                )
            except ValueError as error:
                raise HistoricalExecutionOwnershipError(str(error)) from error

            windows = window_repository.list_for_operation(operation.id)

            # Running windows require reconciliation before new execution.
            if any(window.status == "running" for window in windows):
                raise ImportLifecycleError(
                    "Operation contains an unresolved historical window"
                )

            # Select the earliest unfinished window, including retries.
            next_window = next(
                (
                    window
                    for window in windows
                    if window.status in ("pending", "retry_wait")
                ),
                None,
            )

            if next_window is None:
                return None

            series = operation.series

            source = MarketDataSourceRepository(session).get_by_id(series.source_id)

            # Ensure the injected provider matches the persisted source.
            if (
                source is None
                or source.code != self._provider.provider_code
                or not source.is_active
            ):
                raise ImportLifecycleError(
                    "Historical operation provider identity mismatch"
                )

            # Reconstruct the request using persisted configuration.
            market_request = MarketDataRequest(
                instrument=series.instrument.symbol,
                feed_code=series.feed_code,
                timeframe=Timeframe(operation.timeframe),
                quote_type=QuoteType(series.quote_type),
                start_time=next_window.requested_start,
                end_time=next_window.requested_end,
            )

            return IngestionRequest(
                market_request=market_request,
                accept_correction=operation.accept_correction,
                execution_context=IngestionExecutionContext(
                    window_id=next_window.id,
                    execution_token=ownership.execution_token,
                ),
            )

    def _finalize_window(
        self,
        *,
        ownership: HistoricalExecutionOwnership,
        request: IngestionRequest,
        result: IngestionResult,
    ) -> tuple[HistoricalWindowStatus, HistoricalRetryAction | None]:
        """Finalize a historical window using its committed import outcome."""

        context = request.execution_context

        if context is None:
            raise ImportLifecycleError("Historical execution context is required")

        if context.execution_token != ownership.execution_token:
            raise HistoricalExecutionOwnershipError(
                "Window execution token does not match ownership"
            )

        with self._session_factory.begin() as session:
            operation_repository = HistoricalIngestionOperationRepository(session)

            window_repository = HistoricalIngestionWindowRepository(session)

            import_repository = MarketDataImportRepository(session)

            # Preserve the operation -> window -> import lock order.
            try:
                operation = operation_repository.require_owned_operation(
                    operation_id=ownership.operation_id,
                    execution_token=ownership.execution_token,
                )
            except ValueError as error:
                raise HistoricalExecutionOwnershipError(str(error)) from error

            window = window_repository.get_by_id_for_update(context.window_id)

            if (
                window is None
                or window.operation_id != operation.id
                or window.status != "running"
            ):
                raise ImportLifecycleError(
                    "Historical window is not eligible for finalization"
                )

            attempts = import_repository.list_for_window(window.id)

            # Only the latest durable attempt may finalize the window.
            if not attempts or attempts[-1].id != result.import_id:
                raise ImportLifecycleError(
                    "Import result does not match the latest attempt"
                )

            record = import_repository.get_by_id_for_update(result.import_id)

            if (
                record is None
                or record.window_id != window.id
                or record.series_id != operation.series_id
                or record.timeframe != operation.timeframe
                or record.requested_start != window.requested_start
                or record.requested_end != window.requested_end
                or record.execution_token != ownership.execution_token
            ):
                raise ImportLifecycleError(
                    "Import attempt does not match historical ownership"
                )

            # Reconstruct and compare the complete persisted outcome.
            durable_result = IngestionResult(
                import_id=record.id,
                series_id=record.series_id,
                status=ImportStatus(record.status),
                received_count=record.received_count,
                inserted_count=record.inserted_count,
                duplicate_count=record.duplicate_count,
                invalid_count=record.invalid_count,
                correction_count=record.correction_count,
                last_committed_open_time=record.last_committed_open_time,
                error_message=record.error_message,
                failure_code=record.failure_code,
            )

            if durable_result != result:
                raise ImportLifecycleError(
                    "Import result differs from committed database state"
                )

            reason = durable_result.error_message

            retry_action: HistoricalRetryAction | None = None
            next_retry_at = None

            # Successful and partial imports do not require retry evaluation.
            if durable_result.status == ImportStatus.COMPLETED:
                status = HistoricalWindowStatus.COMPLETED

            elif durable_result.status == ImportStatus.PARTIAL:
                status = HistoricalWindowStatus.PARTIAL

            else:
                # Evaluate failures using durable operation configuration.
                decision = HistoricalRetryPolicy.evaluate(
                    failure_code=durable_result.failure_code,
                    attempt_number=record.attempt_number,
                    max_attempts=operation.max_attempts_per_window,
                    base_delay_seconds=operation.retry_base_delay_seconds,
                    jitter_sample=random(),
                    policy_version=operation.retry_policy_version,
                )

                retry_action = decision.action

                if retry_action is HistoricalRetryAction.RETRY:
                    delay = decision.delay_seconds

                    if delay is None:
                        raise ImportLifecycleError(
                            "Retry decision is missing its delay"
                        )

                    # Calculate the schedule using PostgreSQL's clock.
                    now = session.scalar(select(func.clock_timestamp()))

                    next_retry_at = now + timedelta(seconds=delay)

                    status = HistoricalWindowStatus.RETRY_WAIT

                elif retry_action in (
                    HistoricalRetryAction.EXHAUSTED,
                    HistoricalRetryAction.FATAL,
                ):
                    status = HistoricalWindowStatus.FAILED

                else:
                    # Do not retry failures requiring manual investigation.
                    raise HistoricalExecutionCoordinationError(
                        "Historical failure requires manual "
                        "investigation or recovery handling"
                    )

            # Persist the decision while holding transactional ownership.
            window_repository.finalize(
                operation_id=operation.id,
                window_id=window.id,
                execution_token=ownership.execution_token,
                status=status,
                reason=reason,
                next_retry_at=next_retry_at,
            )

        # Return the decision only after the transaction commits.
        return status, retry_action

    def _finalize_operation(
        self,
        *,
        ownership: HistoricalExecutionOwnership,
        fatal_reason: str | None = None,
        pause_reason: str | None = None,
    ) -> HistoricalOperationResult:
        """Stop the historical operation using database-derived progress."""

        # Fatal termination and pausing are mutually exclusive.
        if fatal_reason is not None and pause_reason is not None:
            raise ValueError("Operation cannot be paused and fatally stopped together")

        with self._session_factory.begin() as session:
            operation_repository = HistoricalIngestionOperationRepository(session)

            progress_repository = HistoricalIngestionProgressRepository(session)

            # Prevent another executor from changing operation state.
            try:
                operation_repository.require_owned_operation(
                    operation_id=ownership.operation_id,
                    execution_token=ownership.execution_token,
                )
            except ValueError as error:
                raise HistoricalExecutionOwnershipError(str(error)) from error

            snapshot = progress_repository.get_snapshot(ownership.operation_id)

            if snapshot is None:
                raise ImportLifecycleError(
                    "Historical operation snapshot is unavailable"
                )

            progress = snapshot.progress

            # Never finalize an operation with unresolved active windows.
            if progress.running_windows or progress.retry_wait_windows:
                raise ImportLifecycleError(
                    "Operation contains unresolved active windows"
                )

            if progress.is_successful:
                status = HistoricalOperationStatus.COMPLETED
                reason = None

            elif progress.is_finished:
                # Follow the existing aggregate outcome contract.
                if progress.completed_windows == 0 and progress.failed_windows > 0:
                    status = HistoricalOperationStatus.FAILED
                    reason = fatal_reason or pause_reason or "Historical windows failed"
                else:
                    status = HistoricalOperationStatus.PARTIAL
                    reason = (
                        fatal_reason
                        or pause_reason
                        or "Historical operation contains incomplete windows"
                    )

            elif fatal_reason is not None:
                # Fatal execution failure may leave pending windows.
                status = HistoricalOperationStatus.FAILED
                reason = fatal_reason

            elif pause_reason is not None:
                # Stop safely while preserving remaining pending work.
                status = HistoricalOperationStatus.PAUSED
                reason = pause_reason

            else:
                raise ImportLifecycleError(
                    "Historical operation still contains pending windows"
                )

            operation_repository.stop(
                operation_id=ownership.operation_id,
                execution_token=ownership.execution_token,
                status=status,
                reason=reason,
            )

            # Build the outcome from persisted state, not local counters.
            result = progress_repository.get_result(ownership.operation_id)

            if result is None:
                raise ImportLifecycleError("Historical operation result is unavailable")

        # Return the final result only after the transaction commits.
        return result

    def _execute_registered_operation(
        self,
        *,
        coordinator: HistoricalExecutionCoordinator,
        ownership: HistoricalExecutionOwnership,
        lock_connection: Connection,
    ) -> HistoricalOperationResult:
        """Execute historical windows under supervised ownership."""

        # Identify the dedicated global lock database session.
        backend_pid = coordinator.get_lock_backend_pid(lock_connection)

        # Retrieve the persisted request pacing configuration.
        request_delay = self._get_request_delay(ownership)

        def renew_heartbeat() -> None:
            """Renew ownership through a worker-owned database session."""

            coordinator.renew_lease_from_worker(
                ownership=ownership,
                lock_backend_pid=backend_pid,
            )

        supervisor = HistoricalExecutionSupervisor(
            renew_lease=renew_heartbeat,
        )

        def check_execution() -> None:
            """Validate local supervision and global downloader access."""

            supervisor.checkpoint()

            # Only the main thread uses the dedicated connection.
            coordinator.verify_global_lock(lock_connection)

        ingestion_service = MarketDataIngestionService(
            session_factory=self._session_factory,
            provider=self._provider,
            allow_orchestrated_execution=True,
            execution_checkpoint=check_execution,
        )

        first_attempt = True
        fatal_reason: str | None = None
        pause_reason: str | None = None

        # Refresh ownership before starting the heartbeat worker.
        coordinator.renew_lease(
            ownership=ownership,
            lock_connection=lock_connection,
        )

        supervisor.start()

        try:
            while True:
                check_execution()

                request = self._select_next_window(ownership)

                if request is None:
                    break

                # Apply normal pacing between provider attempts.
                if not first_attempt:
                    supervisor.wait(request_delay)

                # Wait for any additional persisted retry delay.
                self._wait_until_window_eligible(
                    ownership=ownership,
                    request=request,
                    supervisor=supervisor,
                )

                check_execution()

                coordinator.verify_ownership(
                    ownership=ownership,
                    lock_connection=lock_connection,
                )

                # Register and execute a new durable import attempt.
                result = ingestion_service.ingest(request)

                first_attempt = False

                check_execution()

                coordinator.verify_ownership(
                    ownership=ownership,
                    lock_connection=lock_connection,
                )

                window_status, retry_action = self._finalize_window(
                    ownership=ownership,
                    request=request,
                    result=result,
                )

                # Revisit the same window after its retry schedule.
                if window_status == HistoricalWindowStatus.RETRY_WAIT:
                    continue

                if retry_action is HistoricalRetryAction.EXHAUSTED:
                    pause_reason = (
                        f"Historical retry budget exhausted: {result.error_message}"
                    )

                    break

                if retry_action is HistoricalRetryAction.FATAL:
                    fatal_reason = (
                        result.error_message or "Fatal historical ingestion failure"
                    )

                    break

        finally:
            # Always stop heartbeat supervision before releasing ownership.
            supervisor.stop()

        # Do not report success after an observed heartbeat failure.
        supervisor.raise_if_failed()

        coordinator.verify_ownership(
            ownership=ownership,
            lock_connection=lock_connection,
        )

        return self._finalize_operation(
            ownership=ownership,
            fatal_reason=fatal_reason,
            pause_reason=pause_reason,
        )

    def _get_request_delay(
        self,
        ownership: HistoricalExecutionOwnership,
    ) -> int:
        """Retrieve the persisted request pacing configuration."""

        with self._session_factory.begin() as session:
            repository = HistoricalIngestionOperationRepository(session)

            try:
                operation = repository.require_owned_operation(
                    operation_id=ownership.operation_id,
                    execution_token=ownership.execution_token,
                )

            except ValueError as error:
                raise HistoricalExecutionOwnershipError(str(error)) from error

            return operation.request_delay_seconds

    def _wait_until_window_eligible(
        self,
        *,
        ownership: HistoricalExecutionOwnership,
        request: IngestionRequest,
        supervisor: HistoricalExecutionSupervisor,
    ) -> None:
        """Wait until the persisted historical retry schedule is eligible."""

        context = request.execution_context

        if context is None:
            raise ImportLifecycleError("Historical execution context is required")

        if context.execution_token != ownership.execution_token:
            raise HistoricalExecutionOwnershipError(
                "Window execution token does not match ownership"
            )

        while True:
            supervisor.checkpoint()

            with self._session_factory.begin() as session:
                operation_repository = HistoricalIngestionOperationRepository(session)

                window_repository = HistoricalIngestionWindowRepository(session)

                # Validate the operation before inspecting its window.
                try:
                    operation_repository.require_owned_operation(
                        operation_id=ownership.operation_id,
                        execution_token=ownership.execution_token,
                    )

                except ValueError as error:
                    raise HistoricalExecutionOwnershipError(str(error)) from error

                window = window_repository.get_by_id_for_update(context.window_id)

                if window is None or window.operation_id != ownership.operation_id:
                    raise ImportLifecycleError(
                        "Historical window does not match operation"
                    )

                # An ordinary pending window needs no retry delay.
                if window.status == HistoricalWindowStatus.PENDING:
                    return

                if window.status != HistoricalWindowStatus.RETRY_WAIT:
                    raise ImportLifecycleError(
                        "Historical window is not eligible for execution"
                    )

                if window.next_retry_at is None:
                    raise ImportLifecycleError("Historical retry schedule is missing")

                # Use PostgreSQL's clock as the scheduling authority.
                now = session.scalar(select(func.clock_timestamp()))

                remaining_seconds = (window.next_retry_at - now).total_seconds()

            # The database transaction has now closed.

            if remaining_seconds <= 0:
                return

            # Wait without holding operation or window row locks.
            supervisor.wait(remaining_seconds)
