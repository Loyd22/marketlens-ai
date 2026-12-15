from collections.abc import Callable

from sqlalchemy import text
from sqlalchemy.exc import (
    IntegrityError,
    InterfaceError,
    OperationalError,
    SQLAlchemyError,
)
from sqlalchemy.orm import Session, sessionmaker

from app.market_data.contracts import (
    MarketDataRequest,
    ProviderCandle,
    Timeframe,
)
from app.market_data.exceptions import (
    CandleNormalizationError,
    HistoricalExecutionCoordinationError,
    HistoricalExecutionOwnershipError,
    ImportFinalizationError,
    ImportLifecycleError,
    InvalidProviderResponseError,
    MarketDataIngestionError,
    MarketDataProviderError,
    PersistenceCommitUncertainError,
    ProviderConnectionError,
    ProviderRateLimitedError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    UnsupportedProviderRequestError,
)
from app.market_data.ingestion_contracts import (
    ImportStatus,
    IngestionFailureCode,
    IngestionRequest,
    IngestionResult,
)
from app.market_data.normalization import normalize_candle
from app.market_data.provider import MarketDataProvider
from app.models.market_data_import import MarketDataImport
from app.repositories.historical_ingestion_window_repository import (
    HistoricalIngestionWindowRepository,
)
from app.repositories.market_data_import_repository import (
    MarketDataImportRepository,
)
from app.services.historical_execution_guard import (
    HistoricalExecutionGuard,
)
from app.services.market_candle_write_service import (
    CandleInput,
    HistoricalCorrectionRequiredError,
    MarketCandleWriteService,
)
from app.services.market_data_identity_service import (
    MarketDataIdentityService,
)


class MarketDataIngestionService:
    """Coordinate historical market data ingestion operations."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        provider: MarketDataProvider,
        *,
        allow_orchestrated_execution: bool = False,
        execution_checkpoint: Callable[[], None] | None = None,
    ) -> None:
        """Initialize persistence, provider and execution dependencies."""

        self._session_factory = session_factory
        self._provider = provider

        # Historical execution remains disabled by default
        # until the orchestration safeguards are complete.
        if not isinstance(allow_orchestrated_execution, bool):
            raise TypeError("allow_orchestrated_execution must be a boolean")

        self._allow_orchestrated_execution = allow_orchestrated_execution

        # Store the optional historical execution checkpoint.
        if execution_checkpoint is not None and not callable(execution_checkpoint):
            raise TypeError("Execution checkpoint must be callable")

        self._execution_checkpoint = execution_checkpoint

    def _resolve_series_id(
        self,
        session: Session,
        request: MarketDataRequest,
    ) -> int:
        """Resolve a registered series using the shared identity service."""

        return MarketDataIdentityService(session).resolve_series_id(
            request=request,
            provider_code=self._provider.provider_code,
        )

    def _initialize_import(
        self,
        request: IngestionRequest,
    ) -> tuple[int, int]:
        """Atomically register and commit a running ingestion attempt."""

        market_request = request.market_request

        with self._session_factory.begin() as session:
            series_id = self._resolve_series_id(
                session,
                market_request,
            )

            import_repository = MarketDataImportRepository(session)

            context = request.execution_context

            if context is None:
                # Preserve existing standalone import registration.
                record = import_repository.create(
                    series_id=series_id,
                    timeframe=market_request.timeframe.value,
                    requested_start=market_request.start_time,
                    requested_end=market_request.end_time,
                )

            else:
                # Acquire the operation and window locks first.
                guard = HistoricalExecutionGuard(session)

                operation, window = guard.lock_execution(
                    request=request,
                    series_id=series_id,
                    require_running_window=False,
                )

                window_repository = HistoricalIngestionWindowRepository(session)

                # Activate only an eligible historical window.
                window_repository.mark_running(
                    operation_id=operation.id,
                    window_id=window.id,
                    execution_token=context.execution_token,
                )

                # Register the next attempt inside the same transaction.
                record = import_repository.create_for_window(
                    operation_id=operation.id,
                    window_id=window.id,
                    execution_token=context.execution_token,
                )

            import_repository.mark_running(record)

            import_id = record.id

        # Return identifiers only after successful transaction commit.
        return import_id, series_id

    def _fetch_candles(
        self,
        request: MarketDataRequest,
    ) -> list[ProviderCandle]:
        """Retrieve and validate candles through the provider abstraction."""

        # Retrieve provider candles without creating a database session.
        candles = self._provider.fetch_candles(request)

        # Enforce the existing provider interface return contract.
        if not isinstance(candles, list):
            raise InvalidProviderResponseError("Provider must return a list of candles")

        previous_open_time = None

        for candle in candles:
            # Reject objects that violate the canonical provider contract.
            if not isinstance(candle, ProviderCandle):
                raise InvalidProviderResponseError(
                    "Provider response contains an invalid candle object"
                )

            # Enforce the requested start-inclusive, end-exclusive range.
            if not (request.start_time <= candle.open_time < request.end_time):
                raise InvalidProviderResponseError(
                    "Provider returned a candle outside the requested range"
                )

            # Require strictly increasing candle opening timestamps.
            if (
                previous_open_time is not None
                and candle.open_time <= previous_open_time
            ):
                raise InvalidProviderResponseError(
                    "Provider candles must have unique, "
                    "chronologically ordered timestamps"
                )

            previous_open_time = candle.open_time

        # Preserve empty responses for later import classification.
        return candles

    def _normalize_batch(
        self,
        candles: list[ProviderCandle],
        *,
        series_id: int,
        timeframe: Timeframe,
    ) -> list[CandleInput]:
        """Convert a provider batch into validated persistence inputs."""

        normalized_candles: list[CandleInput] = []

        # Normalize each candle using the existing normalization rules.
        for candle in candles:
            normalized = normalize_candle(
                candle,
                series_id=series_id,
                timeframe=timeframe,
            )

            normalized_candles.append(normalized)

        # Return only after every candle has passed normalization.
        return normalized_candles

    def _lock_import_for_request(
        self,
        session: Session,
        *,
        import_id: int,
        series_id: int,
        request: IngestionRequest,
    ) -> MarketDataImport | None:
        """Lock an import after validating historical execution ownership."""

        # Check cancellation before acquiring transactional locks.
        self._check_execution(request)

        guard = HistoricalExecutionGuard(session)

        if request.is_orchestrated:
            # Preserve the operation -> window -> import lock order.
            guard.lock_execution(
                request=request,
                series_id=series_id,
                require_running_window=True,
            )

        import_repository = MarketDataImportRepository(session)

        record = import_repository.get_by_id_for_update(import_id)

        if record is not None:
            guard.validate_import_association(
                record,
                request,
            )

            # Only the latest historical attempt may be processed.
            if request.execution_context is not None:
                attempts = import_repository.list_for_window(
                    request.execution_context.window_id
                )

                if not attempts or attempts[-1].id != record.id:
                    raise ImportLifecycleError(
                        "Import is not the latest historical attempt"
                    )

        # Recheck cancellation after acquiring transactional locks.
        self._check_execution(request)

        return record

    def _validate_persistence_import(
        self,
        record: MarketDataImport | None,
        *,
        series_id: int,
        request: IngestionRequest,
    ) -> MarketDataImport:
        """Validate a locked import before processing its candle batch."""

        # Ensure the import exists.
        if record is None:
            raise ImportLifecycleError("Import record does not exist")

        # Prevent writes against pending or finalized imports.
        if record.status != ImportStatus.RUNNING.value:
            raise ImportLifecycleError("Only running imports can persist candles")

        market_request = request.market_request

        # Ensure the import belongs to the expected series and request.
        if (
            record.series_id != series_id
            or record.timeframe != market_request.timeframe.value
            or record.requested_start != market_request.start_time
            or record.requested_end != market_request.end_time
        ):
            raise ImportLifecycleError(
                "Import record does not match the ingestion request"
            )

        # Phase 4.6 supports a single batch per import.
        # Reject imports that already contain processing progress.
        if (
            record.received_count != 0
            or record.inserted_count != 0
            or record.duplicate_count != 0
            or record.invalid_count != 0
            or record.correction_count != 0
            or record.last_committed_open_time is not None
        ):
            raise ImportLifecycleError("Import already contains processing progress")

        return record

    def _write_batch(
        self,
        session: Session,
        candles: list[CandleInput],
        *,
        import_id: int,
        accept_correction: bool,
    ) -> tuple[int, int, int]:
        """Write candles and collect their outcomes within a transaction."""

        write_service = MarketCandleWriteService(session)

        inserted_count = 0
        duplicate_count = 0
        correction_count = 0

        for candle in candles:
            # Delegate candle and revision persistence to the write service.
            outcome = write_service.save(
                candle=candle,
                import_id=import_id,
                accept_correction=accept_correction,
            )

            # Classify the outcome without repeating persistence logic.
            if outcome == "inserted":
                inserted_count += 1

            elif outcome == "unchanged":
                duplicate_count += 1

            elif outcome == "corrected":
                correction_count += 1

            else:
                # Reject unexpected write service behavior.
                raise MarketDataIngestionError(
                    f"Unexpected candle write outcome: {outcome}"
                )

        return (
            inserted_count,
            duplicate_count,
            correction_count,
        )

    def _persist_batch(
        self,
        candles: list[CandleInput],
        *,
        import_id: int,
        series_id: int,
        request: IngestionRequest,
    ) -> IngestionResult:
        """Persist a normalized batch and preserve uncertain commit evidence."""

        # No terminal result has been prepared yet.
        result: IngestionResult | None = None

        try:
            # Own Transaction B and its database session.
            with self._session_factory.begin() as session:
                import_repository = MarketDataImportRepository(session)

                # Lock the import to prevent concurrent finalization.
                record = self._lock_import_for_request(
                    session,
                    import_id=import_id,
                    series_id=series_id,
                    request=request,
                )

                # Validate the latest database state.
                record = self._validate_persistence_import(
                    record,
                    series_id=series_id,
                    request=request,
                )

                if not candles:
                    # Empty data does not prove historical coverage.
                    import_repository.mark_partial(
                        record,
                        reason=(
                            "Provider returned no candles; "
                            "historical coverage is unconfirmed"
                        ),
                    )

                else:
                    # Preserve strict chronological ordering.
                    for previous, current in zip(
                        candles,
                        candles[1:],
                    ):
                        if current.open_time <= previous.open_time:
                            raise MarketDataIngestionError(
                                "Normalized batch must be strictly ordered"
                            )

                    # Write all candles and revisions atomically.
                    (
                        inserted_count,
                        duplicate_count,
                        correction_count,
                    ) = self._write_batch(
                        session,
                        candles,
                        import_id=import_id,
                        accept_correction=request.accept_correction,
                    )

                    # Update processing counters.
                    record.received_count = len(candles)
                    record.inserted_count = inserted_count
                    record.duplicate_count = duplicate_count
                    record.correction_count = correction_count
                    record.invalid_count = 0

                    # Flush counters before repository refresh operations.
                    session.flush()

                    # Record the latest successfully processed candle.
                    import_repository.record_checkpoint(
                        record,
                        last_committed_open_time=candles[-1].open_time,
                    )

                    # Finalize the processed batch.
                    import_repository.mark_completed(record)

                # Capture the intended terminal result before commit.
                # Roll back the batch if execution was interrupted.
                self._check_execution(request)

                result = self._build_ingestion_result(record)

        except (OperationalError, InterfaceError, IntegrityError) as error:
            # A database failure before result construction has no
            # prepared terminal result to recover.
            if result is None:
                raise

            # Preserve the intended result when transaction exit fails.
            raise PersistenceCommitUncertainError(
                expected_result=result,
            ) from error

        # The transaction must commit before returning a successful result.
        assert result is not None

        return result

    def _finalize_failed_import(
        self,
        *,
        import_id: int,
        series_id: int,
        request: IngestionRequest,
        received_count: int,
        invalid_count: int,
        error_message: str,
        failure_code: IngestionFailureCode | None = None,
    ) -> IngestionResult:
        """Persist a confirmed and authorized ingestion failure."""

        result = IngestionResult(
            import_id=import_id,
            series_id=series_id,
            status=ImportStatus.FAILED,
            received_count=received_count,
            inserted_count=0,
            duplicate_count=0,
            invalid_count=invalid_count,
            correction_count=0,
            last_committed_open_time=None,
            error_message=error_message,
            failure_code=failure_code,
        )

        with self._session_factory.begin() as session:
            import_repository = MarketDataImportRepository(session)

            # Validate ownership before changing import metadata.
            record = self._lock_import_for_request(
                session,
                import_id=import_id,
                series_id=series_id,
                request=request,
            )

            record = self._validate_persistence_import(
                record,
                series_id=series_id,
                request=request,
            )

            record.received_count = result.received_count
            record.invalid_count = result.invalid_count

            # Preserve counters before repository refresh operations.
            session.flush()

            # Persist failure metadata.
            # Persist failure metadata.
            if failure_code is None:
                import_repository.mark_failed(
                    record,
                    error_message=result.error_message,
                )
            else:
                import_repository.mark_failed(
                    record,
                    error_message=result.error_message,
                    failure_code=failure_code,
                )

            # Roll back failure metadata if execution was interrupted.
            self._check_execution(request)

        # Return the confirmed failure only after committing.
        return result

    @staticmethod
    def _classify_failure(
        error: Exception,
    ) -> IngestionFailureCode:
        """Map known ingestion failures to stable machine-readable codes."""

        if isinstance(error, ProviderTimeoutError):
            return IngestionFailureCode.PROVIDER_TIMEOUT

        if isinstance(error, ProviderConnectionError):
            return IngestionFailureCode.PROVIDER_CONNECTION

        # Classify specialized provider failures before their parent type.
        if isinstance(error, ProviderRateLimitedError):
            return IngestionFailureCode.PROVIDER_RATE_LIMITED

        if isinstance(error, ProviderUnavailableError):
            return IngestionFailureCode.PROVIDER_UNAVAILABLE

        if isinstance(error, UnsupportedProviderRequestError):
            return IngestionFailureCode.UNSUPPORTED_REQUEST

        if isinstance(error, InvalidProviderResponseError):
            return IngestionFailureCode.INVALID_PROVIDER_RESPONSE

        if isinstance(error, MarketDataProviderError):
            return IngestionFailureCode.PROVIDER_ERROR

        if isinstance(error, CandleNormalizationError):
            return IngestionFailureCode.NORMALIZATION_FAILED

        if isinstance(error, HistoricalCorrectionRequiredError):
            return IngestionFailureCode.CORRECTION_REQUIRED

        if isinstance(
            error,
            (
                OperationalError,
                InterfaceError,
                IntegrityError,
                PersistenceCommitUncertainError,
            ),
        ):
            return IngestionFailureCode.PERSISTENCE_FAILED

        # Do not silently classify unexpected programming errors.
        raise TypeError(f"Unsupported ingestion failure: {type(error).__name__}")

    @staticmethod
    def _format_failure_message(
        error: Exception,
    ) -> str:
        """Create a diagnostic message for a known ingestion failure."""

        # Preserve the exception classification and diagnostic message.
        error_type = type(error).__name__
        message = str(error).strip()

        if not message:
            return error_type

        return f"{error_type}: {message}"

    def _record_confirmed_failure(
        self,
        *,
        import_id: int,
        series_id: int,
        request: IngestionRequest,
        received_count: int,
        invalid_count: int,
        error: Exception,
    ) -> IngestionResult:
        """Classify and finalize known failures without hiding ownership loss."""

        error_message = self._format_failure_message(error)

        try:
            if request.is_orchestrated:
                # Attach structured classification to historical failures.
                return self._finalize_failed_import(
                    import_id=import_id,
                    series_id=series_id,
                    request=request,
                    received_count=received_count,
                    invalid_count=invalid_count,
                    error_message=error_message,
                    failure_code=self._classify_failure(error),
                )

            # Preserve the existing standalone failure behavior.
            return self._finalize_failed_import(
                import_id=import_id,
                series_id=series_id,
                request=request,
                received_count=received_count,
                invalid_count=invalid_count,
                error_message=error_message,
            )

        except (
            HistoricalExecutionOwnershipError,
            HistoricalExecutionCoordinationError,
        ):
            # An unauthorized executor must stop without finalizing.
            raise

        except Exception as finalization_error:
            # Preserve uncertainty when failure persistence cannot be confirmed.
            raise ImportFinalizationError(
                f"Could not confirm failure finalization "
                f"for import {import_id}; "
                f"original failure: {type(error).__name__}"
            ) from finalization_error

    def _reconcile_persistence_outcome(
        self,
        *,
        import_id: int,
        series_id: int,
        request: IngestionRequest,
        received_count: int,
        error: Exception,
        expected_result: IngestionResult | None = None,
    ) -> IngestionResult:
        """Resolve a persistence failure using locked database state."""

        # Prepare structured failure metadata for historical attempts.
        failure_code = (
            self._classify_failure(error) if request.is_orchestrated else None
        )

        failure_result = IngestionResult(
            import_id=import_id,
            series_id=series_id,
            status=ImportStatus.FAILED,
            received_count=received_count,
            error_message=(f"{type(error).__name__}: Market data persistence failed"),
            failure_code=failure_code,
        )

        try:
            # Own an independent reconciliation transaction.
            with self._session_factory.begin() as session:
                # Bound database lock and statement waits.
                session.execute(text("SET LOCAL lock_timeout = '5s'"))
                session.execute(text("SET LOCAL statement_timeout = '10s'"))

                import_repository = MarketDataImportRepository(session)

                # Lock and retrieve the latest committed import state.
                record = self._lock_import_for_request(
                    session,
                    import_id=import_id,
                    series_id=series_id,
                    request=request,
                )

                if record is None:
                    raise ImportFinalizationError(f"Import {import_id} does not exist")

                market_request = request.market_request

                # Verify that the record belongs to the expected request.
                if (
                    record.id != import_id
                    or record.series_id != series_id
                    or record.timeframe != market_request.timeframe.value
                    or record.requested_start != market_request.start_time
                    or record.requested_end != market_request.end_time
                ):
                    raise ImportFinalizationError(
                        f"Import {import_id} identity mismatch"
                    )

                # Recover an already committed successful or partial result.
                if record.status in (
                    ImportStatus.COMPLETED.value,
                    ImportStatus.PARTIAL.value,
                ):
                    result = self._build_ingestion_result(record)

                    # Require evidence of the intended terminal result.
                    if (
                        expected_result is None
                        or result != expected_result
                        or result.received_count != received_count
                    ):
                        raise ImportFinalizationError(
                            f"Import {import_id} terminal result mismatch"
                        )

                elif record.status == ImportStatus.RUNNING.value:
                    # Confirm that no previous batch progress survived.
                    record = self._validate_persistence_import(
                        record,
                        series_id=series_id,
                        request=request,
                    )

                    # Record failure while still holding the same row lock.
                    record.received_count = failure_result.received_count
                    record.invalid_count = 0

                    # Preserve counters before the repository refreshes.
                    session.flush()

                    # Persist structured failure metadata for historical imports.
                    if failure_code is None:
                        import_repository.mark_failed(
                            record,
                            error_message=failure_result.error_message,
                        )
                    else:
                        import_repository.mark_failed(
                            record,
                            error_message=failure_result.error_message,
                            failure_code=failure_code,
                        )

                    result = self._build_ingestion_result(record)

                    # Verify the exact intended failure metadata.
                    if result != failure_result:
                        raise ImportFinalizationError(
                            f"Import {import_id} failure result mismatch"
                        )

                else:
                    # Never overwrite an unexpected lifecycle state.
                    raise ImportFinalizationError(
                        f"Import {import_id} has an unexpected "
                        f"reconciliation status: {record.status}"
                    )

                self._check_execution(request)

            # Return only after reconciliation commits successfully.
            return result

        except (
            HistoricalExecutionOwnershipError,
            HistoricalExecutionCoordinationError,
        ):
            # Leave reconciliation to the currently authorized executor.
            raise

        except (
            SQLAlchemyError,
            ImportLifecycleError,
            ValueError,
        ) as reconciliation_error:
            # Preserve the cause without claiming a confirmed outcome.
            raise ImportFinalizationError(
                f"Could not reconcile persistence outcome "
                f"for import {import_id}; "
                f"original failure: {type(error).__name__}"
            ) from reconciliation_error

    def ingest(
        self,
        request: IngestionRequest,
    ) -> IngestionResult:
        """Execute a single historical market data ingestion request."""

        # Validate the public service input.
        if not isinstance(request, IngestionRequest):
            raise TypeError("request must be an IngestionRequest")

        # Reject orchestrated execution until transactional fencing is implemented.
        # Historical ingestion requires explicit controlled enablement.
        if request.is_orchestrated and not self._allow_orchestrated_execution:
            raise MarketDataIngestionError(
                "Historical orchestrated ingestion is not supported yet"
            )

        # Transaction A: create and commit the running import.
        # Verify execution before registering a new attempt.
        self._check_execution(request)

        import_id, series_id = self._initialize_import(request)

        # Stop before provider retrieval if ownership was interrupted.
        self._check_execution(request)

        market_request = request.market_request

        # Retrieve provider data outside database transactions.
        try:
            provider_candles = self._fetch_candles(market_request)

        except MarketDataProviderError as error:
            # No validated candle collection was returned.
            return self._record_confirmed_failure(
                import_id=import_id,
                series_id=series_id,
                request=request,
                received_count=0,
                invalid_count=0,
                error=error,
            )

        # Count successfully retrieved candles.
        # Reject retrieved data when execution is no longer authorized.
        self._check_execution(request)

        received_count = len(provider_candles)

        # Normalize all candles before opening Transaction B.
        try:
            normalized_candles = self._normalize_batch(
                provider_candles,
                series_id=series_id,
                timeframe=market_request.timeframe,
            )

        except CandleNormalizationError as error:
            # Fail-fast normalization detected an invalid candle.
            return self._record_confirmed_failure(
                import_id=import_id,
                series_id=series_id,
                request=request,
                received_count=received_count,
                invalid_count=1,
                error=error,
            )

        # Transaction B: persist and finalize the normalized batch.
        try:
            return self._persist_batch(
                normalized_candles,
                import_id=import_id,
                series_id=series_id,
                request=request,
            )

        except PersistenceCommitUncertainError as error:
            # Recover the intended terminal result if it was committed.
            return self._reconcile_persistence_outcome(
                import_id=import_id,
                series_id=series_id,
                request=request,
                received_count=received_count,
                error=error,
                expected_result=error.expected_result,
            )

        except (
            HistoricalCorrectionRequiredError,
            OperationalError,
            InterfaceError,
            IntegrityError,
        ) as error:
            # Reconcile known persistence failures before marking failed.
            return self._reconcile_persistence_outcome(
                import_id=import_id,
                series_id=series_id,
                request=request,
                received_count=received_count,
                error=error,
            )

    @staticmethod
    def _build_ingestion_result(
        record: MarketDataImport,
    ) -> IngestionResult:
        """Map durable import metadata into a validated terminal result."""

        return IngestionResult(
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
            failure_code=(
                IngestionFailureCode(record.failure_code)
                if record.failure_code is not None
                else None
            ),
        )

    def _check_execution(
        self,
        request: IngestionRequest,
    ) -> None:
        """Check historical cancellation without affecting standalone imports."""

        if request.is_orchestrated and self._execution_checkpoint is not None:
            self._execution_checkpoint()
