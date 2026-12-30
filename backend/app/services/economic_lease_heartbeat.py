"""Independent lease renewal for economic ingestion."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from threading import Event, Thread
from time import monotonic

from app.economic_context.exceptions import (
    EconomicRefreshOwnershipError,
    InvalidEconomicContractError,
)

MAX_HEARTBEAT_DURATION_SECONDS = 600

HEARTBEAT_SHUTDOWN_TIMEOUT_SECONDS = 15


class EconomicHeartbeatShutdownError(EconomicRefreshOwnershipError):
    """Error kapag hindi ligtas na mapatigil ang heartbeat."""


@contextmanager
def maintain_economic_lease(
    renew_lease: Callable[[], None],
    *,
    interval_seconds: float,
) -> Iterator[None]:
    """Panatilihin ang worker lease habang may external request."""

    if not 0 < interval_seconds <= 30:
        raise InvalidEconomicContractError("Invalid economic heartbeat interval.")

    stop_event = Event()

    failure: Exception | None = None

    deadline = monotonic() + MAX_HEARTBEAT_DURATION_SECONDS

    def heartbeat_loop() -> None:
        """Paulit-ulit na i-renew ang lease sa sariling thread."""

        nonlocal failure

        while not stop_event.is_set():
            remaining = deadline - monotonic()

            if remaining <= 0:
                failure = TimeoutError("Economic heartbeat duration exceeded.")

                stop_event.set()
                return

            wait_seconds = min(
                interval_seconds,
                remaining,
            )

            if stop_event.wait(wait_seconds):
                return

            if monotonic() >= deadline:
                failure = TimeoutError("Economic heartbeat duration exceeded.")

                stop_event.set()
                return

            try:
                renew_lease()

            except Exception as error:
                # Itigil ang renewal kapag hindi na sigurado ang ownership.
                failure = error

                stop_event.set()
                return

    thread = Thread(
        target=heartbeat_loop,
        name="economic-lease-heartbeat",
        daemon=True,
    )

    thread.start()

    try:
        yield

    finally:
        # Patigilin muna ang heartbeat bago mag-persist.
        stop_event.set()

        thread.join(timeout=HEARTBEAT_SHUTDOWN_TIMEOUT_SECONDS)

        if thread.is_alive():
            raise EconomicHeartbeatShutdownError(
                "Economic heartbeat shutdown could not be confirmed."
            )

        if failure is not None:
            raise EconomicRefreshOwnershipError(
                "Economic execution heartbeat failed."
            ) from failure

        if monotonic() >= deadline:
            raise EconomicRefreshOwnershipError(
                "Economic retrieval exceeded its heartbeat budget."
            )
