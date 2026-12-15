from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.cli import historical_downloader as cli
from app.market_data.contracts import QuoteType, Timeframe
from app.market_data.exceptions import (
    HistoricalDownloaderBusyError,
    HistoricalExecutionCoordinationError,
    HistoricalExecutionOwnershipError,
)
from app.market_data.historical_ingestion_contracts import (
    HistoricalOperationStatus,
)


def _plan_arguments() -> list[str]:
    """Return a valid historical planning command."""

    return [
        "plan",
        "--timeframe",
        "H1",
        "--start",
        "2026-11-01",
        "--end",
        "2026-11-21",
    ]


def _execute_arguments() -> list[str]:
    """Return an explicitly authorized execution command."""

    return [
        "execute",
        "--operation-id",
        "1",
        "--expected-database",
        "marketlens",
        "--execute",
    ]


@pytest.mark.parametrize(
    "value",
    [
        "2026-02-30",
        "2026-13-01",
        "20261101",
        "2026-1-1",
        "invalid",
    ],
)
def test_cli_rejects_invalid_date(value: str) -> None:
    """Reject malformed and nonexistent calendar dates."""

    arguments = _plan_arguments()
    arguments[arguments.index("--start") + 1] = value

    with pytest.raises(SystemExit) as error:
        cli.main(arguments)

    assert error.value.code == 2


@pytest.mark.parametrize(
    "value",
    [
        "0",
        "-1",
        "abc",
        "1.5",
        "9223372036854775808",
    ],
)
def test_cli_rejects_invalid_operation_id(value: str) -> None:
    """Reject identifiers outside the positive BIGINT range."""

    arguments = _execute_arguments()
    arguments[arguments.index("--operation-id") + 1] = value

    with pytest.raises(SystemExit) as error:
        cli.main(arguments)

    assert error.value.code == 2


def test_cli_requires_execution_authorization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prevent execution without explicit authorization."""

    handler = Mock()
    monkeypatch.setattr(cli, "_run_execute", handler)

    arguments = _execute_arguments()
    arguments.remove("--execute")

    with pytest.raises(SystemExit) as error:
        cli.main(arguments)

    assert error.value.code == 2
    handler.assert_not_called()


def test_cli_rejects_test_database_argument() -> None:
    """Prevent selecting the test database through the public CLI."""

    arguments = _execute_arguments()
    arguments[arguments.index("--expected-database") + 1] = "marketlens_test"

    with pytest.raises(SystemExit) as error:
        cli.main(arguments)

    assert error.value.code == 2


def test_build_request_preserves_configuration() -> None:
    """Construct a valid canonical historical request."""

    arguments = _plan_arguments() + [
        "--window-days",
        "5",
        "--max-attempts",
        "4",
        "--retry-base-delay-seconds",
        "10",
        "--request-delay-seconds",
        "3",
    ]

    args = cli.build_parser().parse_args(arguments)
    request = cli._build_request(args)

    market_request = request.market_request

    assert market_request.instrument == "XAU/USD"
    assert market_request.feed_code == "default"
    assert market_request.timeframe == Timeframe.H1
    assert market_request.quote_type == QuoteType.BID

    assert market_request.start_time == datetime(2026, 11, 1, tzinfo=timezone.utc)

    assert market_request.end_time == datetime(2026, 11, 21, tzinfo=timezone.utc)

    assert request.window_days == 5
    assert request.max_attempts_per_window == 4
    assert request.retry_base_delay_seconds == 10
    assert request.request_delay_seconds == 3
    assert request.retry_policy_version == 1
    assert request.accept_correction is False


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("2026-11-01", "2026-11-01"),
        ("2026-11-21", "2026-11-01"),
        ("2026-11-01", "2099-01-01"),
    ],
)
def test_cli_rejects_invalid_historical_range(
    start: str,
    end: str,
) -> None:
    """Reject reversed, empty and future historical intervals."""

    arguments = _plan_arguments()

    arguments[arguments.index("--start") + 1] = start
    arguments[arguments.index("--end") + 1] = end

    assert cli.main(arguments) == 1


def test_plan_does_not_access_database_or_provider(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Generate a plan without database or external access."""

    database_factory = Mock()
    provider_factory = Mock()
    settings_factory = Mock()

    monkeypatch.setattr(cli, "get_session_factory", database_factory)

    monkeypatch.setattr(cli, "DukascopyProvider", provider_factory)

    monkeypatch.setattr(cli, "get_settings", settings_factory)

    result = cli.main(_plan_arguments())

    output = capsys.readouterr().out

    assert result == 0
    assert "Total windows:        3" in output
    assert "Maximum attempts:     9" in output

    database_factory.assert_not_called()
    provider_factory.assert_not_called()
    settings_factory.assert_not_called()


@pytest.mark.parametrize(
    ("host", "configured_database", "expected_database"),
    [
        ("remote.example.com", "marketlens", "marketlens"),
        ("localhost", "marketlens_test", "marketlens"),
        ("localhost", "marketlens", "marketlens_test"),
    ],
)
def test_database_guard_rejects_invalid_configuration(
    monkeypatch: pytest.MonkeyPatch,
    host: str,
    configured_database: str,
    expected_database: str,
) -> None:
    """Reject unsafe configuration before opening a session."""

    settings = SimpleNamespace(
        postgres_host=host,
        postgres_db=configured_database,
    )

    monkeypatch.setattr(cli, "get_settings", lambda: settings)

    session_factory = Mock()

    with pytest.raises(RuntimeError):
        cli._verify_database(
            session_factory,
            expected_database,
        )

    session_factory.assert_not_called()


def _mock_database_factory(
    actual_database: str,
) -> Mock:
    """Create a mocked session factory with a database identity."""

    session = Mock()
    session.scalar.return_value = actual_database

    context = Mock()
    context.__enter__ = Mock(return_value=session)
    context.__exit__ = Mock(return_value=False)

    session_factory = Mock(return_value=context)

    return session_factory


@pytest.mark.parametrize(
    "actual_database",
    ["marketlens_test", "postgres", "other_database"],
)
def test_database_guard_rejects_connected_database_mismatch(
    monkeypatch: pytest.MonkeyPatch,
    actual_database: str,
) -> None:
    """Reject an unexpected connected PostgreSQL database."""

    settings = SimpleNamespace(
        postgres_host="127.0.0.1",
        postgres_db="marketlens",
    )

    monkeypatch.setattr(cli, "get_settings", lambda: settings)

    session_factory = _mock_database_factory(actual_database)

    with pytest.raises(RuntimeError):
        cli._verify_database(
            session_factory,
            "marketlens",
        )


@pytest.mark.parametrize(
    "host",
    ["127.0.0.1", "localhost", "::1"],
)
def test_database_guard_accepts_local_application_database(
    monkeypatch: pytest.MonkeyPatch,
    host: str,
) -> None:
    """Accept a correctly configured local application database."""

    settings = SimpleNamespace(
        postgres_host=host,
        postgres_db="marketlens",
    )

    monkeypatch.setattr(cli, "get_settings", lambda: settings)

    session_factory = _mock_database_factory("marketlens")

    result = cli._verify_database(
        session_factory,
        "marketlens",
    )

    assert result == "marketlens"
    session_factory.assert_called_once()


@pytest.mark.parametrize(
    ("arguments", "handler_name"),
    [
        (
            [
                "plan",
                "--timeframe",
                "H1",
                "--start",
                "2026-11-01",
                "--end",
                "2026-11-21",
            ],
            "_run_plan",
        ),
        (
            [
                "register",
                "--timeframe",
                "H1",
                "--start",
                "2026-11-01",
                "--end",
                "2026-11-21",
                "--expected-database",
                "marketlens",
            ],
            "_run_register",
        ),
        (
            [
                "status",
                "--operation-id",
                "1",
                "--expected-database",
                "marketlens",
            ],
            "_run_status",
        ),
        (
            [
                "list",
                "--expected-database",
                "marketlens",
            ],
            "_run_list",
        ),
        (
            [
                "execute",
                "--operation-id",
                "1",
                "--expected-database",
                "marketlens",
                "--execute",
            ],
            "_run_execute",
        ),
    ],
)
def test_cli_dispatches_to_correct_handler(
    monkeypatch: pytest.MonkeyPatch,
    arguments: list[str],
    handler_name: str,
) -> None:
    """Dispatch each command to its corresponding handler."""

    handler = Mock(return_value=0)

    monkeypatch.setattr(cli, handler_name, handler)

    assert cli.main(arguments) == 0
    handler.assert_called_once()

    parsed_arguments = handler.call_args.args[0]

    assert parsed_arguments.command == arguments[0]


@pytest.mark.parametrize(
    ("status", "expected_exit_code"),
    [
        (HistoricalOperationStatus.COMPLETED, 0),
        (HistoricalOperationStatus.PARTIAL, 3),
        (HistoricalOperationStatus.PAUSED, 4),
        (HistoricalOperationStatus.FAILED, 1),
    ],
)
def test_execution_exit_code_mapping(
    status: HistoricalOperationStatus,
    expected_exit_code: int,
) -> None:
    """Map historical outcomes to their documented exit codes."""

    result = Mock()
    result.status = status

    assert cli._get_execution_exit_code(result) == expected_exit_code


@pytest.mark.parametrize(
    ("exception", "expected_message"),
    [
        (
            HistoricalDownloaderBusyError("internal diagnostic"),
            "Another historical downloader",
        ),
        (
            HistoricalExecutionOwnershipError("internal diagnostic"),
            "ownership could not be acquired",
        ),
        (
            HistoricalExecutionCoordinationError("internal diagnostic"),
            "Historical execution suspended",
        ),
        (
            SQLAlchemyError("internal diagnostic"),
            "database operation failed",
        ),
        (
            ValueError("internal diagnostic"),
            "ValueError",
        ),
    ],
)
def test_cli_handles_execution_errors_safely(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    exception: Exception,
    expected_message: str,
) -> None:
    """Return failure without exposing internal diagnostics."""

    handler = Mock(side_effect=exception)

    monkeypatch.setattr(cli, "_run_execute", handler)

    result = cli.main(_execute_arguments())

    output = capsys.readouterr().err

    assert result == 1
    assert expected_message in output
    assert "internal diagnostic" not in output


def test_cli_handles_keyboard_interrupt(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Report user interruption without claiming success."""

    handler = Mock(side_effect=KeyboardInterrupt)

    monkeypatch.setattr(cli, "_run_execute", handler)

    result = cli.main(_execute_arguments())

    output = capsys.readouterr().err

    assert result == 130
    assert "interrupted by the user" in output
    assert "Inspect the operation status" in output
