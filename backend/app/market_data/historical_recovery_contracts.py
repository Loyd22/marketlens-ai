from dataclasses import dataclass

from app.market_data.historical_ingestion_contracts import (
    HistoricalWindowStatus,
)
from app.market_data.historical_retry_policy import (
    HistoricalRetryAction,
)


@dataclass(frozen=True)
class HistoricalRecoveryResult:
    """Represent the outcome of historical window reconciliation."""

    operation_id: int
    window_id: int | None = None
    window_status: HistoricalWindowStatus | None = None
    retry_action: HistoricalRetryAction | None = None
    error_message: str | None = None

    @property
    def requires_stop(self) -> bool:
        """Indicate whether normal ingestion must not continue."""

        return self.retry_action in (
            HistoricalRetryAction.FATAL,
            HistoricalRetryAction.EXHAUSTED,
            HistoricalRetryAction.SUSPEND,
        )

    def __post_init__(self) -> None:
        """Validate recovery identity and outcome consistency."""

        # Require a valid persisted operation identifier.
        if (
            isinstance(self.operation_id, bool)
            or not isinstance(self.operation_id, int)
            or not 1 <= self.operation_id <= 9_223_372_036_854_775_807
        ):
            raise ValueError("Invalid historical operation ID")

        # An empty reconciliation result cannot contain window metadata.
        if self.window_id is None:
            if (
                self.window_status is not None
                or self.retry_action is not None
                or self.error_message is not None
            ):
                raise ValueError("Empty recovery result contains unexpected metadata")

            return

        if (
            isinstance(self.window_id, bool)
            or not isinstance(self.window_id, int)
            or not 1 <= self.window_id <= 9_223_372_036_854_775_807
        ):
            raise ValueError("Invalid historical window ID")

        # Accept only reconciled window states.
        if self.window_status not in (
            HistoricalWindowStatus.COMPLETED,
            HistoricalWindowStatus.PARTIAL,
            HistoricalWindowStatus.FAILED,
            HistoricalWindowStatus.RETRY_WAIT,
        ):
            raise ValueError("Invalid recovered window status")

        if self.window_status == HistoricalWindowStatus.COMPLETED:
            if self.retry_action is not None or self.error_message is not None:
                raise ValueError("Completed recovery cannot contain failure metadata")

            return

        # Non-completed outcomes require diagnostic information.
        if not isinstance(self.error_message, str) or not self.error_message.strip():
            raise ValueError("Recovered window requires diagnostic information")

        if self.window_status == HistoricalWindowStatus.PARTIAL:
            if self.retry_action is not None:
                raise ValueError("Partial recovery cannot contain a retry decision")

        elif self.window_status == HistoricalWindowStatus.RETRY_WAIT:
            if self.retry_action != HistoricalRetryAction.RETRY:
                raise ValueError("Retry-wait recovery requires a retry decision")

        elif self.retry_action not in (
            HistoricalRetryAction.EXHAUSTED,
            HistoricalRetryAction.FATAL,
        ):
            raise ValueError("Failed recovery requires a terminal failure decision")
