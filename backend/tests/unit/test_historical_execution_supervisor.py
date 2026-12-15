from threading import Event
from unittest.mock import Mock

import pytest

from app.market_data.exceptions import (
    HistoricalExecutionCoordinationError,
)
from app.services.historical_execution_supervisor import (
    HistoricalExecutionSupervisor,
)


def test_supervisor_renews_lease() -> None:
    """Renew execution ownership independently of the main thread."""

    renewed = Event()

    def renew() -> None:
        """Signal that the heartbeat worker executed."""

        renewed.set()

    supervisor = HistoricalExecutionSupervisor(
        renew_lease=renew,
        heartbeat_interval_seconds=0.01,
    )

    supervisor.start()

    try:
        assert renewed.wait(timeout=5)
        supervisor.checkpoint()

    finally:
        supervisor.stop()


def test_supervisor_propagates_heartbeat_failure() -> None:
    """Reject further execution after heartbeat renewal fails."""

    renew = Mock(side_effect=RuntimeError("Simulated heartbeat failure"))

    supervisor = HistoricalExecutionSupervisor(
        renew_lease=renew,
        heartbeat_interval_seconds=0.01,
    )

    supervisor.start()

    try:
        # The heartbeat failure must interrupt the pacing wait.
        with pytest.raises(
            HistoricalExecutionCoordinationError,
            match="heartbeat failed",
        ) as captured:
            supervisor.wait(5)

        assert isinstance(
            captured.value.__cause__,
            RuntimeError,
        )

    finally:
        supervisor.stop()

    renew.assert_called_once()


def test_supervisor_rejects_execution_after_stop() -> None:
    """Prevent new execution after supervision shuts down."""

    supervisor = HistoricalExecutionSupervisor(
        renew_lease=Mock(),
    )

    supervisor.start()
    supervisor.stop()

    with pytest.raises(
        HistoricalExecutionCoordinationError,
        match="supervisor is stopped",
    ):
        supervisor.checkpoint()


def test_supervisor_rejects_negative_pacing() -> None:
    """Reject invalid pacing configuration."""

    supervisor = HistoricalExecutionSupervisor(
        renew_lease=Mock(),
    )

    with pytest.raises(
        ValueError,
        match="Pacing delay cannot be negative",
    ):
        supervisor.wait(-1)


@pytest.mark.parametrize(
    "interval",
    [0, -1, 120, 121],
)
def test_supervisor_rejects_invalid_interval(
    interval: float,
) -> None:
    """Reject invalid heartbeat timing configuration."""

    with pytest.raises(ValueError):
        HistoricalExecutionSupervisor(
            renew_lease=Mock(),
            heartbeat_interval_seconds=interval,
        )
