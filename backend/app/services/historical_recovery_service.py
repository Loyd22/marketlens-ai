from datetime import timedelta
from random import random

from sqlalchemy import func, select, text
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session, sessionmaker

from app.market_data.exceptions import (
    HistoricalExecutionCoordinationError,
    HistoricalExecutionOwnershipError,
    ImportLifecycleError,
)
from app.market_data.historical_ingestion_contracts import (
    HistoricalWindowStatus,
)
from app.market_data.historical_recovery_contracts import (
    HistoricalRecoveryResult,
)
from app.market_data.historical_retry_policy import (
    HistoricalRetryAction,
    HistoricalRetryPolicy,
)
from app.market_data.ingestion_contracts import (
    ImportStatus,
    IngestionResult,
)
from app.models.historical_ingestion_operation import (
    HistoricalIngestionOperation,
)
from app.models.historical_ingestion_window import (
    HistoricalIngestionWindow,
)
from app.models.market_data_import import MarketDataImport
from app.repositories.historical_ingestion_operation_repository import (
    HistoricalIngestionOperationRepository,
)
from app.repositories.historical_ingestion_window_repository import (
    HistoricalIngestionWindowRepository,
)
from app.repositories.market_data_import_repository import (
    MarketDataImportRepository,
)
from app.services.historical_execution_coordinator import (
    HistoricalExecutionCoordinator,
    HistoricalExecutionOwnership,
)


class HistoricalRecoveryService:
    """Reconcile interrupted historical ingestion state."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        coordinator: HistoricalExecutionCoordinator,
    ) -> None:
        """Initialize transactional recovery dependencies."""

        self._session_factory = session_factory
        self._coordinator = coordinator

    @staticmethod
    def _validate_attempt_history(
        *,
        operation: HistoricalIngestionOperation,
        window: HistoricalIngestionWindow,
        attempts: list[MarketDataImport],
    ) -> None:
        """Validate durable attempt identity, ordering and lifecycle."""

        if not attempts:
            raise ImportLifecycleError("Historical window has no import attempts")

        # Reject attempt history exceeding the configured budget.
        if len(attempts) > operation.max_attempts_per_window:
            raise ImportLifecycleError("Historical attempt budget is inconsistent")

        for number, attempt in enumerate(attempts, start=1):
            # Require contiguous attempt numbering.
            if attempt.attempt_number != number:
                raise ImportLifecycleError(
                    "Historical attempt sequence is inconsistent"
                )

            # Validate persisted financial identity and ownership metadata.
            if (
                attempt.window_id != window.id
                or attempt.series_id != operation.series_id
                or attempt.timeframe != operation.timeframe
                or attempt.requested_start != window.requested_start
                or attempt.requested_end != window.requested_end
                or attempt.execution_token is None
            ):
                raise ImportLifecycleError("Historical attempt identity mismatch")

            # Every attempt preceding the latest must have failed.
            if number < len(attempts) and attempt.status != ImportStatus.FAILED.value:
                raise ImportLifecycleError(
                    "Historical attempt history contains an unexpected previous outcome"
                )

    @staticmethod
    def _build_durable_result(
        record: MarketDataImport,
    ) -> IngestionResult:
        """Reconstruct a validated terminal import result."""

        return IngestionResult(
            import_id=record.id,
            series_id=record.series_id,
            status=ImportStatus(record.status),
            received_count=record.received_count,
            inserted_count=record.inserted_count,
            duplicate_count=record.duplicate_count,
            invalid_count=record.invalid_count,
            correction_count=record.correction_count,
            last_committed_open_time=(record.last_committed_open_time),
            error_message=record.error_message,
            failure_code=record.failure_code,
        )

    @staticmethod
    def _validate_financial_evidence(
        *,
        record: MarketDataImport,
        repository: MarketDataImportRepository,
    ) -> None:
        """Verify revision counts and committed checkpoint consistency."""

        # Each inserted or corrected candle creates one revision.
        expected_revision_count = record.inserted_count + record.correction_count

        actual_revision_count = repository.count_committed_revisions(record.id)

        if actual_revision_count != expected_revision_count:
            raise ImportLifecycleError(
                "Historical import revision evidence is inconsistent"
            )

        # A committed checkpoint must belong to the import's range.
        checkpoint = record.last_committed_open_time

        if checkpoint is not None and not (
            record.requested_start <= checkpoint < record.requested_end
        ):
            raise ImportLifecycleError(
                "Historical import checkpoint is outside its range"
            )

    def _reconcile_running_window(
        self,
        session: Session,
        *,
        operation: HistoricalIngestionOperation,
        window: HistoricalIngestionWindow,
        ownership: HistoricalExecutionOwnership,
    ) -> HistoricalRecoveryResult:
        """Reconcile the latest interrupted import attempt."""

        import_repository = MarketDataImportRepository(session)

        window_repository = HistoricalIngestionWindowRepository(session)

        # Inspect the complete persisted attempt sequence.
        attempts = import_repository.list_for_window(window.id)

        self._validate_attempt_history(
            operation=operation,
            window=window,
            attempts=attempts,
        )

        # Lock the latest attempt before evaluating its outcome.
        record = import_repository.get_by_id_for_update(attempts[-1].id)

        if record is None:
            raise ImportLifecycleError("Latest historical attempt is unavailable")

        # Recovery must reconcile a previous execution generation.
        if record.execution_token == ownership.execution_token:
            raise ImportLifecycleError(
                "Recovery cannot reconcile its own active attempt"
            )

        # An interrupted running attempt may be safely abandoned
        # only after the repository validates financial evidence.
        if record.status == ImportStatus.RUNNING.value:
            record = import_repository.mark_abandoned_for_recovery(
                operation_id=operation.id,
                window_id=window.id,
                import_id=record.id,
                execution_token=ownership.execution_token,
            )

        # Only terminal import outcomes can finalize a window.
        if record.status not in (
            ImportStatus.COMPLETED.value,
            ImportStatus.PARTIAL.value,
            ImportStatus.FAILED.value,
        ):
            raise ImportLifecycleError("Unexpected historical import recovery status")

        result = self._build_durable_result(record)

        self._validate_financial_evidence(
            record=record,
            repository=import_repository,
        )

        retry_action = None
        next_retry_at = None
        reason = result.error_message

        # Preserve previously committed successful outcomes.
        if result.status is ImportStatus.COMPLETED:
            status = HistoricalWindowStatus.COMPLETED

        elif result.status is ImportStatus.PARTIAL:
            status = HistoricalWindowStatus.PARTIAL

        else:
            # Evaluate the reconciled failure using persisted configuration.
            decision = HistoricalRetryPolicy.evaluate_recovery(
                failure_code=result.failure_code,
                attempt_number=record.attempt_number,
                max_attempts=operation.max_attempts_per_window,
                base_delay_seconds=(operation.retry_base_delay_seconds),
                jitter_sample=random(),
                policy_version=operation.retry_policy_version,
            )

            retry_action = decision.action

            if retry_action is HistoricalRetryAction.RETRY:
                if decision.delay_seconds is None:
                    raise ImportLifecycleError("Recovery retry decision has no delay")

                now = session.scalar(select(func.clock_timestamp()))

                next_retry_at = now + timedelta(seconds=decision.delay_seconds)

                status = HistoricalWindowStatus.RETRY_WAIT

            elif retry_action in (
                HistoricalRetryAction.EXHAUSTED,
                HistoricalRetryAction.FATAL,
            ):
                status = HistoricalWindowStatus.FAILED

            else:
                # Do not silently retry an unsafe recovery outcome.
                raise HistoricalExecutionCoordinationError(
                    "Historical recovery requires manual investigation"
                )

        # Reconcile the window under the replacement ownership.
        window_repository.finalize(
            operation_id=operation.id,
            window_id=window.id,
            execution_token=ownership.execution_token,
            status=status,
            reason=reason,
            next_retry_at=next_retry_at,
        )

        return HistoricalRecoveryResult(
            operation_id=operation.id,
            window_id=window.id,
            window_status=status,
            retry_action=retry_action,
            error_message=reason,
        )

    def _validate_window_history(
        self,
        *,
        session: Session,
        operation: HistoricalIngestionOperation,
        windows: list[HistoricalIngestionWindow],
    ) -> None:
        """Validate persisted window order and attempt associations."""

        expected_start = operation.requested_start
        unresolved_seen = False

        # Retrieve operation attempts together to avoid per-window queries.
        attempts = list(
            session.scalars(
                select(MarketDataImport)
                .join(
                    HistoricalIngestionWindow,
                    MarketDataImport.window_id == HistoricalIngestionWindow.id,
                )
                .where(HistoricalIngestionWindow.operation_id == operation.id)
                .order_by(
                    MarketDataImport.window_id,
                    MarketDataImport.attempt_number,
                )
                .execution_options(populate_existing=True)
            )
        )

        attempts_by_window: dict[int, list[MarketDataImport]] = {}

        for attempt in attempts:
            attempts_by_window.setdefault(
                attempt.window_id,
                [],
            ).append(attempt)

        for number, window in enumerate(windows, start=1):
            # Preserve the contiguous historical download plan.
            if (
                window.operation_id != operation.id
                or window.window_number != number
                or window.requested_start != expected_start
                or window.requested_end <= window.requested_start
                or window.requested_end > operation.requested_end
                or window.requested_end - window.requested_start
                > timedelta(days=operation.window_days)
            ):
                raise ImportLifecycleError("Historical window plan is inconsistent")

            expected_start = window.requested_end

            history = attempts_by_window.get(window.id, [])

            if window.status == HistoricalWindowStatus.PENDING:
                if history:
                    raise ImportLifecycleError(
                        "Pending window contains import attempts"
                    )

                unresolved_seen = True
                continue

            # Execution must never advance past unresolved work.
            if unresolved_seen:
                raise ImportLifecycleError(
                    "Historical window execution order is inconsistent"
                )

            self._validate_attempt_history(
                operation=operation,
                window=window,
                attempts=history,
            )

            latest = history[-1]

            # Validate earlier failed attempts without modifying them.
            for previous in history[:-1]:
                result = self._build_durable_result(previous)

                decision = HistoricalRetryPolicy.evaluate_recovery(
                    failure_code=result.failure_code,
                    attempt_number=previous.attempt_number,
                    max_attempts=operation.max_attempts_per_window,
                    base_delay_seconds=operation.retry_base_delay_seconds,
                    jitter_sample=0.0,
                    policy_version=operation.retry_policy_version,
                )

                if decision.action is not HistoricalRetryAction.RETRY:
                    raise ImportLifecycleError(
                        "Attempt history contains an unauthorized retry"
                    )

            if window.status == HistoricalWindowStatus.RUNNING:
                if latest.status not in (
                    ImportStatus.RUNNING.value,
                    ImportStatus.COMPLETED.value,
                    ImportStatus.PARTIAL.value,
                    ImportStatus.FAILED.value,
                ):
                    raise ImportLifecycleError(
                        "Running window has an invalid import outcome"
                    )

                unresolved_seen = True
                continue

            expected_status = (
                ImportStatus.FAILED.value
                if window.status == HistoricalWindowStatus.RETRY_WAIT
                else window.status
            )

            if latest.status != expected_status:
                raise ImportLifecycleError(
                    "Historical window outcome differs from its import"
                )

            # Validate the terminal result metadata.
            durable_result = self._build_durable_result(latest)

            if window.status == HistoricalWindowStatus.RETRY_WAIT:
                unresolved_seen = True

            elif window.status == HistoricalWindowStatus.FAILED:
                decision = HistoricalRetryPolicy.evaluate_recovery(
                    failure_code=durable_result.failure_code,
                    attempt_number=latest.attempt_number,
                    max_attempts=operation.max_attempts_per_window,
                    base_delay_seconds=operation.retry_base_delay_seconds,
                    jitter_sample=0.0,
                    policy_version=operation.retry_policy_version,
                )

                if decision.action not in (
                    HistoricalRetryAction.EXHAUSTED,
                    HistoricalRetryAction.FATAL,
                ):
                    raise ImportLifecycleError(
                        "Failed window has an invalid stop decision"
                    )

                # Fatal failures must not have later executed windows.
                if decision.action is HistoricalRetryAction.FATAL:
                    later_windows = windows[number:]

                    if any(
                        item.status != HistoricalWindowStatus.PENDING
                        for item in later_windows
                    ):
                        raise ImportLifecycleError(
                            "Execution continued after a fatal failure"
                        )

        if expected_start != operation.requested_end:
            raise ImportLifecycleError(
                "Historical window plan does not cover operation range"
            )

    def _recover_interrupted_stop(
        self,
        *,
        session: Session,
        operation: HistoricalIngestionOperation,
        windows: list[HistoricalIngestionWindow],
    ) -> HistoricalRecoveryResult:
        """Recover a stop decision committed before an operation stopped."""

        # Find the most recently executed terminal window.
        last_executed = next(
            (
                window
                for window in reversed(windows)
                if window.status != HistoricalWindowStatus.PENDING
            ),
            None,
        )

        if (
            last_executed is None
            or last_executed.status != HistoricalWindowStatus.FAILED
        ):
            return HistoricalRecoveryResult(
                operation_id=operation.id,
            )

        window_repository = HistoricalIngestionWindowRepository(session)

        import_repository = MarketDataImportRepository(session)

        # Preserve operation -> window -> import lock ordering.
        window = window_repository.get_by_id_for_update(last_executed.id)

        if window is None or window.operation_id != operation.id:
            raise ImportLifecycleError("Historical stop recovery window is unavailable")

        attempts = import_repository.list_for_window(window.id)

        self._validate_attempt_history(
            operation=operation,
            window=window,
            attempts=attempts,
        )

        record = import_repository.get_by_id_for_update(attempts[-1].id)

        if record is None or record.status != ImportStatus.FAILED.value:
            raise ImportLifecycleError(
                "Historical stop recovery requires a failed import"
            )

        result = self._build_durable_result(record)

        self._validate_financial_evidence(
            record=record,
            repository=import_repository,
        )

        # Reconstruct the original stop classification.
        decision = HistoricalRetryPolicy.evaluate_recovery(
            failure_code=result.failure_code,
            attempt_number=record.attempt_number,
            max_attempts=operation.max_attempts_per_window,
            base_delay_seconds=operation.retry_base_delay_seconds,
            jitter_sample=0.0,
            policy_version=operation.retry_policy_version,
        )

        if decision.action not in (
            HistoricalRetryAction.FATAL,
            HistoricalRetryAction.EXHAUSTED,
        ):
            raise ImportLifecycleError("Historical stop decision cannot be recovered")

        # Return the stop decision without reopening the failed window.
        return HistoricalRecoveryResult(
            operation_id=operation.id,
            window_id=window.id,
            window_status=HistoricalWindowStatus.FAILED,
            retry_action=decision.action,
            error_message=result.error_message,
        )

    def reconcile(
        self,
        *,
        ownership: HistoricalExecutionOwnership,
        lock_connection: Connection,
    ) -> HistoricalRecoveryResult:
        """Reconcile interrupted state under replacement ownership."""

        # Require global downloader exclusivity before reconciliation.
        self._coordinator.verify_global_lock(lock_connection)

        with self._session_factory.begin() as session:
            # Bound recovery statement and row-lock waiting times.
            session.execute(text("SET LOCAL lock_timeout = '5s'"))

            session.execute(text("SET LOCAL statement_timeout = '10s'"))

            operation_repository = HistoricalIngestionOperationRepository(session)

            window_repository = HistoricalIngestionWindowRepository(session)

            import_repository = MarketDataImportRepository(session)

            # Lock and validate the current operation owner.
            try:
                operation = operation_repository.require_owned_operation(
                    operation_id=ownership.operation_id,
                    execution_token=ownership.execution_token,
                )

            except ValueError as error:
                raise HistoricalExecutionOwnershipError(str(error)) from error

            windows = window_repository.list_for_operation(operation.id)

            if not windows:
                raise ImportLifecycleError(
                    "Historical operation has no registered windows"
                )

            # Validate the complete operation's persisted execution history.
            self._validate_window_history(
                session=session,
                operation=operation,
                windows=windows,
            )

            active_windows = [
                window
                for window in windows
                if window.status
                in (
                    HistoricalWindowStatus.RUNNING.value,
                    HistoricalWindowStatus.RETRY_WAIT.value,
                )
            ]

            # Sequential execution permits at most one active window.
            if len(active_windows) > 1:
                raise ImportLifecycleError(
                    "Historical operation contains multiple active windows"
                )

            if not active_windows:
                # Recover a stop decision that survived an interruption.
                result = self._recover_interrupted_stop(
                    session=session,
                    operation=operation,
                    windows=windows,
                )

            else:
                window = window_repository.get_by_id_for_update(active_windows[0].id)

                if window is None or window.operation_id != operation.id:
                    raise ImportLifecycleError(
                        "Historical recovery window identity mismatch"
                    )

                # An active window must be the earliest unresolved window.
                earliest_unresolved = next(
                    (
                        item
                        for item in windows
                        if item.status
                        in (
                            "pending",
                            "running",
                            "retry_wait",
                        )
                    ),
                    None,
                )

                if earliest_unresolved is None or earliest_unresolved.id != window.id:
                    raise ImportLifecycleError(
                        "Historical recovery window order is inconsistent"
                    )

                if window.status == HistoricalWindowStatus.RETRY_WAIT:
                    # Preserve a previously committed retry decision.
                    attempts = import_repository.list_for_window(window.id)

                    self._validate_attempt_history(
                        operation=operation,
                        window=window,
                        attempts=attempts,
                    )

                    latest = import_repository.get_by_id_for_update(attempts[-1].id)

                    if (
                        latest is None
                        or latest.status != ImportStatus.FAILED.value
                        or window.next_retry_at is None
                        or latest.attempt_number >= operation.max_attempts_per_window
                    ):
                        raise ImportLifecycleError(
                            "Persisted retry schedule is inconsistent"
                        )

                    durable_result = self._build_durable_result(latest)

                    self._validate_financial_evidence(
                        record=latest,
                        repository=import_repository,
                    )

                    # Validate eligibility without recalculating the schedule.
                    decision = HistoricalRetryPolicy.evaluate_recovery(
                        failure_code=durable_result.failure_code,
                        attempt_number=latest.attempt_number,
                        max_attempts=operation.max_attempts_per_window,
                        base_delay_seconds=(operation.retry_base_delay_seconds),
                        jitter_sample=0.0,
                        policy_version=operation.retry_policy_version,
                    )

                    if decision.action is not HistoricalRetryAction.RETRY:
                        raise ImportLifecycleError(
                            "Persisted retry has an unsafe failure classification"
                        )

                    result = HistoricalRecoveryResult(
                        operation_id=operation.id,
                        window_id=window.id,
                        window_status=HistoricalWindowStatus.RETRY_WAIT,
                        retry_action=HistoricalRetryAction.RETRY,
                        error_message=window.error_message,
                    )

                elif window.status == HistoricalWindowStatus.RUNNING:
                    result = self._reconcile_running_window(
                        session,
                        operation=operation,
                        window=window,
                        ownership=ownership,
                    )

                else:
                    raise ImportLifecycleError(
                        "Unexpected active window recovery status"
                    )

            # Reject commit if downloader exclusivity was lost.
            self._coordinator.verify_global_lock(lock_connection)

        # Confirm global ownership after committing reconciliation.
        self._coordinator.verify_global_lock(lock_connection)

        return result
