from sqlalchemy import select
from sqlalchemy.orm import Session

from app.market_data.exceptions import (
    HistoricalExecutionOwnershipError,
    ImportLifecycleError,
)
from app.market_data.ingestion_contracts import IngestionRequest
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


class HistoricalExecutionGuard:
    """Protect historical ingestion transactions through ownership fencing."""

    def __init__(self, session: Session) -> None:
        """Initialize the guard with the caller's transaction session."""

        self.session = session

    def lock_execution(
        self,
        *,
        request: IngestionRequest,
        series_id: int,
        require_running_window: bool,
    ) -> tuple[
        HistoricalIngestionOperation,
        HistoricalIngestionWindow,
    ]:
        """Lock and validate the historical operation and its window."""

        context = request.execution_context

        if context is None:
            raise ImportLifecycleError("Historical execution context is required")

        # Resolve the parent ID without locking the child row first.
        operation_id = self.session.scalar(
            select(HistoricalIngestionWindow.operation_id).where(
                HistoricalIngestionWindow.id == context.window_id
            )
        )

        if operation_id is None:
            raise ImportLifecycleError("Historical execution window does not exist")

        operation_repository = HistoricalIngestionOperationRepository(self.session)

        # Lock the operation before acquiring any child row lock.
        try:
            operation = operation_repository.require_owned_operation(
                operation_id=operation_id,
                execution_token=context.execution_token,
            )

        except ValueError as error:
            raise HistoricalExecutionOwnershipError(str(error)) from error

        window_repository = HistoricalIngestionWindowRepository(self.session)

        # Lock the window after validating parent ownership.
        window = window_repository.get_by_id_for_update(context.window_id)

        if window is None:
            raise ImportLifecycleError("Historical execution window does not exist")

        # Revalidate the association after acquiring both locks.
        if window.operation_id != operation.id:
            raise ImportLifecycleError(
                "Historical window operation association mismatch"
            )

        market_request = request.market_request

        # Ensure execution matches the persisted financial configuration.
        if (
            operation.series_id != series_id
            or operation.timeframe != market_request.timeframe.value
            or window.requested_start != market_request.start_time
            or window.requested_end != market_request.end_time
            or operation.accept_correction != request.accept_correction
        ):
            raise ImportLifecycleError(
                "Historical execution does not match persisted configuration"
            )

        if require_running_window and window.status != "running":
            raise ImportLifecycleError("Historical execution requires a running window")

        return operation, window

    @staticmethod
    def validate_import_association(
        record: MarketDataImport,
        request: IngestionRequest,
    ) -> None:
        """Ensure an import belongs to the expected execution context."""

        context = request.execution_context

        if context is None:
            # Prevent standalone requests from bypassing historical fencing.
            if (
                record.window_id is not None
                or record.attempt_number is not None
                or record.execution_token is not None
            ):
                raise ImportLifecycleError(
                    "Standalone ingestion cannot modify a historical attempt"
                )

            return

        # Historical attempts must match both the window and owner token.
        if (
            record.window_id != context.window_id
            or record.execution_token != context.execution_token
            or record.attempt_number is None
            or record.attempt_number < 1
        ):
            raise ImportLifecycleError(
                "Import does not match historical execution context"
            )
