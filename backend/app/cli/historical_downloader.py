import argparse
import sys
from datetime import date, datetime, time, timezone

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.database import get_engine, get_session_factory
from app.market_data.adapters.dukascopy import DukascopyProvider
from app.market_data.contracts import (
    MarketDataRequest,
    QuoteType,
    Timeframe,
)
from app.market_data.exceptions import (
    HistoricalDownloaderBusyError,
    HistoricalExecutionCoordinationError,
    HistoricalExecutionOwnershipError,
    MarketDataIngestionError,
)
from app.market_data.historical_ingestion_contracts import (
    HistoricalIngestionRequest,
    HistoricalOperationResult,
    HistoricalOperationStatus,
)
from app.market_data.historical_window_planner import (
    HistoricalWindowPlanner,
)
from app.repositories.historical_ingestion_operation_repository import (
    HistoricalIngestionOperationRepository,
)
from app.repositories.historical_ingestion_progress_repository import (
    HistoricalIngestionProgressRepository,
    HistoricalOperationSnapshot,
)
from app.services.historical_execution_coordinator import (
    HistoricalExecutionCoordinator,
)
from app.services.historical_ingestion_service import (
    HistoricalIngestionService,
)

# Restrict the initial CLI to the local MarketLens application.
_ALLOWED_DATABASE = "marketlens"
_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

# Define the initially supported financial identity.
_INSTRUMENT = "XAU/USD"
_PROVIDER_CODE = "dukascopy"
_FEED_CODE = "default"
_QUOTE_TYPE = QuoteType.BID

# Define command-line exit codes for operational outcomes.
_EXIT_SUCCESS = 0
_EXIT_ERROR = 1
_EXIT_PARTIAL = 3
_EXIT_PAUSED = 4
_EXIT_INTERRUPTED = 130


def _parse_utc_date(value: str) -> datetime:
    """Convert a YYYY-MM-DD argument into midnight UTC."""

    try:
        parsed_date = date.fromisoformat(value)

        # Require the canonical YYYY-MM-DD format.
        if parsed_date.isoformat() != value:
            raise ValueError("Non-canonical date format")

    except ValueError:
        raise argparse.ArgumentTypeError("Date must use YYYY-MM-DD format") from None

    return datetime.combine(
        parsed_date,
        time.min,
        tzinfo=timezone.utc,
    )


def _parse_operation_id(value: str) -> int:
    """Validate an operation ID against the PostgreSQL BIGINT range."""

    try:
        operation_id = int(value)

    except ValueError:
        raise argparse.ArgumentTypeError("Operation ID must be an integer") from None

    if not 1 <= operation_id <= 9_223_372_036_854_775_807:
        raise argparse.ArgumentTypeError("Operation ID must be a positive BIGINT")

    return operation_id


def _add_request_arguments(
    parser: argparse.ArgumentParser,
) -> None:
    """Register arguments shared by plan and register commands."""

    parser.add_argument(
        "--timeframe",
        choices=[item.value for item in Timeframe],
        required=True,
        help="Historical candle timeframe",
    )

    parser.add_argument(
        "--start",
        type=_parse_utc_date,
        required=True,
        help="Inclusive start date in YYYY-MM-DD UTC format",
    )

    parser.add_argument(
        "--end",
        type=_parse_utc_date,
        required=True,
        help="Exclusive end date in YYYY-MM-DD UTC format",
    )

    parser.add_argument(
        "--window-days",
        type=int,
        choices=range(1, 8),
        default=7,
        help="Download window duration (default: 7 days)",
    )

    parser.add_argument(
        "--max-attempts",
        type=int,
        choices=range(1, 6),
        default=3,
        help="Maximum attempts per window (default: 3)",
    )

    parser.add_argument(
        "--retry-base-delay-seconds",
        type=int,
        default=5,
        help="Base retry delay in seconds (default: 5)",
    )

    parser.add_argument(
        "--request-delay-seconds",
        type=int,
        default=2,
        help="Delay between provider attempts (default: 2)",
    )


def _add_database_argument(
    parser: argparse.ArgumentParser,
) -> None:
    """Require explicit identification of the target database."""

    parser.add_argument(
        "--expected-database",
        required=True,
        choices=[_ALLOWED_DATABASE],
        help="Expected local PostgreSQL database",
    )


def build_parser() -> argparse.ArgumentParser:
    """Create the historical downloader command-line interface."""

    parser = argparse.ArgumentParser(
        description="MarketLens AI historical market data downloader",
        allow_abbrev=False,
    )

    commands = parser.add_subparsers(
        dest="command",
        required=True,
        help="Available historical downloader commands",
    )

    # Preview a historical download without database access.
    plan_parser = commands.add_parser(
        "plan",
        help="Preview a historical download plan",
        allow_abbrev=False,
    )

    _add_request_arguments(plan_parser)

    # Register an operation without downloading candles.
    register_parser = commands.add_parser(
        "register",
        help="Register a historical ingestion operation",
        allow_abbrev=False,
    )

    _add_request_arguments(register_parser)
    _add_database_argument(register_parser)

    # Start, resume or recover a registered operation.
    execute_parser = commands.add_parser(
        "execute",
        help="Execute or resume a registered operation",
        allow_abbrev=False,
    )

    execute_parser.add_argument(
        "--operation-id",
        type=_parse_operation_id,
        required=True,
        help="Registered historical operation ID",
    )

    execute_parser.add_argument(
        "--execute",
        action="store_true",
        required=True,
        help="Explicitly authorize historical execution",
    )

    _add_database_argument(execute_parser)

    # Inspect a persisted operation.
    status_parser = commands.add_parser(
        "status",
        help="Inspect historical operation progress",
        allow_abbrev=False,
    )

    status_parser.add_argument(
        "--operation-id",
        type=_parse_operation_id,
        required=True,
        help="Registered historical operation ID",
    )

    _add_database_argument(status_parser)

    # List registered operations.
    list_parser = commands.add_parser(
        "list",
        help="List registered historical operations",
        allow_abbrev=False,
    )

    _add_database_argument(list_parser)

    list_parser.add_argument(
        "--limit",
        type=int,
        choices=range(1, 101),
        default=20,
        help="Maximum operations to display (default: 20)",
    )

    return parser


def _build_request(
    args: argparse.Namespace,
) -> HistoricalIngestionRequest:
    """Convert validated CLI arguments into a historical request."""

    # Reject requests extending into the future.
    if args.end > datetime.now(timezone.utc):
        raise ValueError("Historical end date cannot be in the future")

    # Build the canonical market data request.
    market_request = MarketDataRequest(
        instrument=_INSTRUMENT,
        feed_code=_FEED_CODE,
        timeframe=Timeframe(args.timeframe),
        quote_type=_QUOTE_TYPE,
        start_time=args.start,
        end_time=args.end,
    )

    # Delegate historical configuration validation to the contract.
    return HistoricalIngestionRequest(
        market_request=market_request,
        window_days=args.window_days,
        accept_correction=False,
        max_attempts_per_window=args.max_attempts,
        retry_base_delay_seconds=args.retry_base_delay_seconds,
        request_delay_seconds=args.request_delay_seconds,
        retry_policy_version=1,
    )


def _verify_database(
    session_factory: sessionmaker[Session],
    expected_database: str,
) -> str:
    """Verify the local application database before operational access."""

    settings = get_settings()

    # Reject non-local database configuration.
    if settings.postgres_host not in _LOCAL_HOSTS:
        raise RuntimeError("Historical downloader requires a local database")

    # Require explicit authorization of the application database.
    if expected_database != _ALLOWED_DATABASE:
        raise RuntimeError("Historical downloader requires the marketlens database")

    # Verify the configured database before opening a connection.
    if settings.postgres_db != expected_database:
        raise RuntimeError("Configured database does not match the expected database")

    # Independently verify the connected database.
    with session_factory() as session:
        actual_database = session.scalar(text("SELECT current_database()"))

    if actual_database != expected_database:
        raise RuntimeError("Connected database does not match the expected database")

    return actual_database


def _get_verified_session_factory(
    args: argparse.Namespace,
) -> sessionmaker[Session]:
    """Initialize database access after validating the target."""

    # Obtain the existing application database factory.
    session_factory = get_session_factory()

    # Prevent access to an unexpected database.
    database = _verify_database(
        session_factory,
        args.expected_database,
    )

    print(f"Database: {database}")

    return session_factory


def _run_plan(
    args: argparse.Namespace,
) -> int:
    """Preview the deterministic historical download plan."""

    request = _build_request(args)

    # Reuse the existing deterministic window planner.
    plans = HistoricalWindowPlanner.plan(request)

    market_request = request.market_request

    # Calculate the maximum number of possible import attempts.
    maximum_attempts = len(plans) * request.max_attempts_per_window

    print("\nMarketLens AI - Historical Download Plan")
    print("-" * 65)

    print(f"Instrument:           {market_request.instrument}")
    print(f"Provider:             {_PROVIDER_CODE}")
    print(f"Feed code:            {market_request.feed_code}")
    print(f"Quote type:           {market_request.quote_type.value}")
    print(f"Timeframe:            {market_request.timeframe.value}")

    print(f"Start (inclusive):    {market_request.start_time.isoformat()}")
    print(f"End (exclusive):      {market_request.end_time.isoformat()}")

    print(f"Window days:          {request.window_days}")
    print(f"Total windows:        {len(plans)}")
    print(f"Attempts per window:  {request.max_attempts_per_window}")
    print(f"Maximum attempts:     {maximum_attempts}")

    print(f"Base retry delay:     {request.retry_base_delay_seconds} seconds")

    print(f"Request delay:        {request.request_delay_seconds} seconds")

    print(f"Accept correction:    {request.accept_correction}")

    # Preview representative boundaries without flooding the terminal.
    print("\nWindow boundaries")
    print("-" * 65)

    for plan in plans[:3]:
        window = plan.market_request

        print(
            f"Window {plan.window_number}: "
            f"{window.start_time.isoformat()} -> "
            f"{window.end_time.isoformat()}"
        )

    if len(plans) > 3:
        if len(plans) > 4:
            print("...")

        last = plans[-1]

        print(
            f"Window {last.window_number}: "
            f"{last.market_request.start_time.isoformat()} -> "
            f"{last.market_request.end_time.isoformat()}"
        )

    print("\nPreview completed.")
    print("No database writes or provider requests were performed.")

    return _EXIT_SUCCESS


def _run_register(
    args: argparse.Namespace,
) -> int:
    """Register a historical operation without downloading candles."""

    # Validate all historical request parameters first.
    request = _build_request(args)

    settings = get_settings()

    # Respect the configured provider request duration limit.
    if request.window_days > settings.dukascopy_max_request_days:
        raise ValueError("Window duration exceeds the configured Dukascopy limit")

    # Verify database safety before registering an operation.
    session_factory = _get_verified_session_factory(args)

    # Initialize the provider without performing network requests.
    provider = DukascopyProvider(settings)

    service = HistoricalIngestionService(
        session_factory=session_factory,
        provider=provider,
    )

    print("\nRegistering historical operation...", flush=True)

    # Persist the operation and complete window plan atomically.
    operation_id = service.register_operation(request)

    # Report the durable ID immediately after successful registration.
    print("\nHistorical operation registered successfully.")
    print(f"Operation ID: {operation_id}", flush=True)
    print("Initial status: pending")
    print("No market data was downloaded.")
    print("Use the status command to inspect the operation.")

    return _EXIT_SUCCESS


def _print_snapshot(
    snapshot: HistoricalOperationSnapshot,
) -> None:
    """Display persisted operation progress and processing statistics."""

    progress = snapshot.progress
    statistics = snapshot.statistics

    print("\nHistorical operation")
    print("-" * 65)

    print(f"Operation ID:       {snapshot.operation_id}")
    print(f"Series ID:          {snapshot.series_id}")
    print(f"Status:             {snapshot.status.value}")

    print("\nWindow progress")
    print("-" * 65)

    print(f"Total windows:      {progress.total_windows}")
    print(f"Pending:            {progress.pending_windows}")
    print(f"Running:            {progress.running_windows}")
    print(f"Retry wait:         {progress.retry_wait_windows}")
    print(f"Completed:          {progress.completed_windows}")
    print(f"Partial:            {progress.partial_windows}")
    print(f"Failed:             {progress.failed_windows}")
    print(f"Remaining:          {progress.remaining_windows}")

    print(f"Execution progress: {progress.progress_percentage:.2f}%")

    print(f"Success percentage: {progress.success_percentage:.2f}%")

    print("\nImport attempt statistics")
    print("-" * 65)

    print(f"Received:           {statistics.received_count}")
    print(f"Inserted:           {statistics.inserted_count}")
    print(f"Duplicate:          {statistics.duplicate_count}")
    print(f"Corrected:          {statistics.correction_count}")
    print(f"Invalid:            {statistics.invalid_count}")
    print(f"Processed:          {statistics.processed_count}")
    print(f"Unprocessed:        {statistics.unprocessed_count}")

    # Avoid printing potentially sensitive persisted diagnostics.
    if snapshot.error_message is not None:
        print("\nDiagnostic: See persisted operation error_message.")


def _print_execution_result(
    result: HistoricalOperationResult,
) -> None:
    """Display the confirmed outcome of historical execution."""

    # Convert the execution result into the existing display contract.
    snapshot = HistoricalOperationSnapshot(
        operation_id=result.operation_id,
        series_id=result.series_id,
        status=result.status,
        progress=result.progress,
        statistics=result.statistics,
        error_message=result.error_message,
    )

    # Reuse the existing progress display instead of duplicating it.
    _print_snapshot(snapshot)

    print("\nExecution outcome")
    print("-" * 65)

    if result.status == HistoricalOperationStatus.COMPLETED:
        print("All historical windows completed successfully.")

    elif result.status == HistoricalOperationStatus.PARTIAL:
        print("Execution finished with incomplete historical windows.")

    elif result.status == HistoricalOperationStatus.PAUSED:
        print("Execution paused with remaining historical windows.")
        print("Use execute with the same operation ID to resume.")

    elif result.status == HistoricalOperationStatus.FAILED:
        print("Historical operation failed.")
        print("Inspect persisted failure information before continuing.")


def _run_status(
    args: argparse.Namespace,
) -> int:
    """Inspect persisted historical operation progress."""

    session_factory = _get_verified_session_factory(args)

    with session_factory() as session:
        repository = HistoricalIngestionProgressRepository(session)

        # Retrieve consistent database-derived progress.
        snapshot = repository.get_snapshot(args.operation_id)

    # Reject unknown operation identifiers.
    if snapshot is None:
        raise ValueError(f"Historical operation {args.operation_id} does not exist")

    _print_snapshot(snapshot)

    return _EXIT_SUCCESS


def _run_list(
    args: argparse.Namespace,
) -> int:
    """Display recently registered historical operations."""

    session_factory = _get_verified_session_factory(args)

    with session_factory() as session:
        repository = HistoricalIngestionOperationRepository(session)

        operations = repository.list_recent(
            limit=args.limit,
        )

        print("\nHistorical operations")
        print("-" * 90)

        if not operations:
            print("No historical operations found.")

            return _EXIT_SUCCESS

        # Display operation identity and persisted lifecycle state.
        print(
            f"{'ID':>8} "
            f"{'Series':>8} "
            f"{'Timeframe':<10} "
            f"{'Status':<12} "
            f"{'Start (UTC)':<12} "
            f"{'End (UTC)':<12}"
        )

        print("-" * 90)

        for operation in operations:
            print(
                f"{operation.id:>8} "
                f"{operation.series_id:>8} "
                f"{operation.timeframe:<10} "
                f"{operation.status:<12} "
                f"{operation.requested_start.astimezone(timezone.utc).date().isoformat():<12} "
                f"{operation.requested_end.astimezone(timezone.utc).date().isoformat():<12}"
            )

        print("-" * 90)
        print(f"Operations displayed: {len(operations)}")

    return _EXIT_SUCCESS


def _get_execution_exit_code(
    result: HistoricalOperationResult,
) -> int:
    """Map a confirmed operation status to a CLI exit code."""

    if result.status == HistoricalOperationStatus.COMPLETED:
        return _EXIT_SUCCESS

    if result.status == HistoricalOperationStatus.PARTIAL:
        return _EXIT_PARTIAL

    if result.status == HistoricalOperationStatus.PAUSED:
        return _EXIT_PAUSED

    # Failed or unexpected outcomes must not report success.
    return _EXIT_ERROR


def _run_execute(
    args: argparse.Namespace,
) -> int:
    """Execute or recover a registered historical operation."""

    # Preserve explicit execution authorization.
    if args.execute is not True:
        raise ValueError("Historical execution requires explicit authorization")

    # Verify database safety before creating execution dependencies.
    session_factory = _get_verified_session_factory(args)

    # Inspect the persisted operation before execution.
    with session_factory() as session:
        operation_repository = HistoricalIngestionOperationRepository(session)

        operation = operation_repository.get_by_id(args.operation_id)

        if operation is None:
            raise ValueError("Historical operation does not exist")

        # Capture persisted configuration while the session is open.
        operation_status = HistoricalOperationStatus(operation.status)

        window_days = operation.window_days
        accept_correction = operation.accept_correction

    # Load the existing application configuration.
    settings = get_settings()

    # Reject execution configurations unsupported by this CLI.
    if accept_correction:
        raise ValueError("Historical corrections are disabled in this CLI")

    if window_days > settings.dukascopy_max_request_days:
        raise ValueError("Operation exceeds the configured Dukascopy window limit")

    # Initialize the existing concrete provider.
    provider = DukascopyProvider(settings)

    # Reuse the same database engine and session factory.
    coordinator = HistoricalExecutionCoordinator(
        engine=get_engine(),
        session_factory=session_factory,
    )

    # Delegate execution and recovery to the application service.
    service = HistoricalIngestionService(
        session_factory=session_factory,
        provider=provider,
    )

    print("\nHistorical execution")
    print("-" * 65)
    print(f"Operation ID:   {args.operation_id}")
    print(f"Current status: {operation_status.value}")

    if operation_status == HistoricalOperationStatus.PENDING:
        print("Requested action: Start operation")

    elif operation_status == HistoricalOperationStatus.PAUSED:
        print("Requested action: Resume operation")

    elif operation_status == HistoricalOperationStatus.RUNNING:
        print("Requested action: Check recovery eligibility")

    else:
        print("Requested action: Retrieve terminal result")

    print("\nProcessing historical operation...", flush=True)

    # The service independently validates the current lifecycle state.
    result = service.execute_operation(
        operation_id=args.operation_id,
        coordinator=coordinator,
    )

    # Report only the confirmed persisted outcome.
    _print_execution_result(result)

    return _get_execution_exit_code(result)


def main(
    argv: list[str] | None = None,
) -> int:
    """Parse and dispatch historical downloader commands."""

    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        # Preview historical windows without database access.
        if args.command == "plan":
            return _run_plan(args)

        # Register a new historical operation.
        if args.command == "register":
            return _run_register(args)

        # Execute, resume or recover a registered operation.
        if args.command == "execute":
            return _run_execute(args)

        # Inspect a specific historical operation.
        if args.command == "status":
            return _run_status(args)

        # List recently registered operations.
        if args.command == "list":
            return _run_list(args)

        print(
            "Unsupported historical downloader command.",
            file=sys.stderr,
        )

        return _EXIT_ERROR

    except KeyboardInterrupt:
        # Preserve durable execution state after user interruption.
        print(
            "\nHistorical execution interrupted by the user.",
            file=sys.stderr,
        )

        print(
            "Inspect the operation status before attempting recovery.",
            file=sys.stderr,
        )

        return _EXIT_INTERRUPTED

    except HistoricalDownloaderBusyError:
        # Prevent competing historical downloaders.
        print(
            "Another historical downloader is already running.",
            file=sys.stderr,
        )

        return _EXIT_ERROR

    except HistoricalExecutionOwnershipError:
        # Reject invalid, changed or unexpired ownership.
        print(
            "Historical execution ownership could not be acquired "
            "or is no longer valid.",
            file=sys.stderr,
        )

        return _EXIT_ERROR

    except HistoricalExecutionCoordinationError:
        # Stop execution when safe coordination cannot be confirmed.
        print(
            "Historical execution suspended. "
            "Inspect the persisted operation before continuing.",
            file=sys.stderr,
        )

        return _EXIT_ERROR

    except SQLAlchemyError:
        # Avoid exposing SQL parameters or database credentials.
        print(
            "Historical downloader database operation failed "
            "or could not be confirmed.",
            file=sys.stderr,
        )

        return _EXIT_ERROR

    except MarketDataIngestionError as error:
        # Report known ingestion failures using sanitized diagnostics.
        print(
            f"Historical downloader failed: {type(error).__name__}",
            file=sys.stderr,
        )

        return _EXIT_ERROR

    except (ValueError, RuntimeError) as error:
        # Report validation failures without exposing raw settings.
        print(
            f"Historical downloader failed: {type(error).__name__}",
            file=sys.stderr,
        )

        return _EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
