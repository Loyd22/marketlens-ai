from collections.abc import Callable
from threading import Event, Thread

from app.market_data.exceptions import (
    HistoricalExecutionCoordinationError,
)


class HistoricalExecutionSupervisor:
    """Maintain execution heartbeats and signal coordination failures."""

    def __init__(
        self,
        renew_lease: Callable[[], None],
        *,
        heartbeat_interval_seconds: float = 30,
    ) -> None:
        """Initialize an independent heartbeat worker."""

        if not 0 < heartbeat_interval_seconds < 120:
            raise ValueError("Heartbeat interval must be between 0 and 120 seconds")

        self._renew_lease = renew_lease
        self._heartbeat_interval = heartbeat_interval_seconds

        self._stop_event = Event()
        self._failure: Exception | None = None

        self._thread = Thread(
            target=self._run,
            name="historical-ingestion-heartbeat",
            daemon=True,
        )

    def start(self) -> None:
        """Start the single-use heartbeat thread."""

        self._thread.start()

    def _run(self) -> None:
        """Renew the lease periodically until stopped or interrupted."""

        while not self._stop_event.wait(self._heartbeat_interval):
            try:
                self._renew_lease()

            except Exception as error:
                # Preserve the original coordination failure.
                self._failure = error

                # Interrupt pacing and prevent further execution.
                self._stop_event.set()
                return

    def raise_if_failed(self) -> None:
        """Prevent execution after a heartbeat failure."""

        if self._failure is not None:
            raise HistoricalExecutionCoordinationError(
                "Historical execution heartbeat failed"
            ) from self._failure

    def checkpoint(self) -> None:
        """Confirm that execution has not been interrupted."""

        self.raise_if_failed()

        if self._stop_event.is_set():
            raise HistoricalExecutionCoordinationError(
                "Historical execution supervisor is stopped"
            )

    def wait(self, seconds: float) -> None:
        """Apply interruptible pacing between provider requests."""

        if seconds < 0:
            raise ValueError("Pacing delay cannot be negative")

        self.checkpoint()

        # Event.wait returns early when execution is interrupted.
        self._stop_event.wait(seconds)

        self.checkpoint()

    def stop(self) -> None:
        """Signal shutdown and wait for the heartbeat worker."""

        self._stop_event.set()

        if self._thread.ident is not None:
            self._thread.join(timeout=15)

        if self._thread.is_alive():
            raise HistoricalExecutionCoordinationError(
                "Historical heartbeat shutdown could not be confirmed"
            )
