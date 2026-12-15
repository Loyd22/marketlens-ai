import argparse
from datetime import datetime, timezone
from time import perf_counter

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.database import get_session_factory
from app.market_data.adapters.dukascopy import DukascopyProvider
from app.market_data.contracts import (
    MarketDataRequest,
    QuoteType,
    Timeframe,
)
from app.market_data.exceptions import MarketDataIngestionError
from app.market_data.ingestion_contracts import (
    ImportStatus,
    IngestionRequest,
    IngestionResult,
)
from app.market_data.provider import MarketDataProvider
from app.services.market_data_ingestion_service import (
    MarketDataIngestionService,
)

# Define a controlled historical verification period.
_START_TIME = datetime(2026, 11, 16, tzinfo=timezone.utc)
_END_TIME = datetime(2026, 11, 17, tzinfo=timezone.utc)

# Previously observed H1 BID count from provider verification.
# Previously observed BID candle counts for each timeframe.
_BASELINE_COUNTS: dict[Timeframe, int] = {
    Timeframe.M1: 1380,
    Timeframe.M5: 276,
    Timeframe.M15: 92,
    Timeframe.H1: 23,
    Timeframe.H4: 6,
    Timeframe.D1: 1,
}

# Restrict this script to the local application database.
_ALLOWED_DATABASE = "marketlens"
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _verify_database(
    session_factory: sessionmaker[Session],
    expected_database: str,
) -> str:
    """Verify the local database before allowing live ingestion."""

    settings = get_settings()

    # Prevent accidental execution against a remote database.
    if settings.postgres_host not in _LOCAL_HOSTS:
        raise RuntimeError("Live ingestion verification requires a local database")

    if expected_database != _ALLOWED_DATABASE:
        raise RuntimeError(f"Expected database must be {_ALLOWED_DATABASE}")

    # Independently verify the connected PostgreSQL database.
    with session_factory() as session:
        actual_database = session.scalar(text("SELECT current_database()"))

    if actual_database != expected_database:
        raise RuntimeError(
            f"Database mismatch: expected {expected_database}, "
            f"connected to {actual_database}"
        )

    return actual_database


def _build_request(
    timeframe: Timeframe,
) -> IngestionRequest:
    """Construct a controlled historical ingestion request."""

    market_request = MarketDataRequest(
        instrument="XAU/USD",
        feed_code="default",
        timeframe=timeframe,
        quote_type=QuoteType.BID,
        start_time=_START_TIME,
        end_time=_END_TIME,
    )

    # Historical corrections remain disabled.
    return IngestionRequest(
        market_request=market_request,
        accept_correction=False,
    )


def _print_request(
    request: IngestionRequest,
    *,
    database: str,
    provider_code: str,
    execute: bool,
) -> None:
    """Display the ingestion configuration before execution."""

    market_request = request.market_request

    mode = "EXECUTE" if execute else "PREVIEW"

    print("\nIngestion configuration")
    print("-" * 65)

    print(f"Mode:              {mode}")
    print(f"Database:          {database}")
    print(f"Provider:          {provider_code}")
    print(f"Instrument:        {market_request.instrument}")
    print(f"Feed code:         {market_request.feed_code}")
    print(f"Timeframe:         {market_request.timeframe.value}")
    print(f"Quote type:        {market_request.quote_type.value}")
    print(f"Start:             {market_request.start_time.isoformat()}")
    print(f"End:               {market_request.end_time.isoformat()}")
    print(f"Accept correction: {request.accept_correction}")
    # Select the baseline associated with the requested timeframe.
    baseline_count = _BASELINE_COUNTS[market_request.timeframe]

    print(f"Baseline count:    {baseline_count}")


def _print_result(
    result: IngestionResult,
    *,
    elapsed: float,
) -> None:
    """Display the confirmed ingestion outcome and processing counters."""

    print("\nIngestion result")
    print("-" * 65)

    print(f"Import ID:         {result.import_id}")
    print(f"Series ID:         {result.series_id}")
    print(f"Status:            {result.status.value}")

    print(f"Received:          {result.received_count}")
    print(f"Inserted:          {result.inserted_count}")
    print(f"Duplicate:         {result.duplicate_count}")
    print(f"Corrected:         {result.correction_count}")
    print(f"Invalid:           {result.invalid_count}")

    print(f"Processed:         {result.processed_count}")
    print(f"Unprocessed:       {result.unprocessed_count}")

    checkpoint = result.last_committed_open_time

    print(f"Last checkpoint:   {checkpoint.isoformat() if checkpoint else 'None'}")

    print(f"Execution time:    {elapsed:.3f} seconds")

    if result.error_message is not None:
        # The durable import record contains the full diagnostic.
        print("Diagnostic:        See persisted import error_message")


def _verify_result(
    result: IngestionResult,
    *,
    timeframe: Timeframe,
) -> None:
    """Verify the ingestion outcome against its timeframe baseline."""

    if result.status != ImportStatus.COMPLETED:
        raise RuntimeError(
            f"Import {result.import_id} ended with status {result.status.value}"
        )

    if result.received_count <= 0:
        raise RuntimeError("No historical candles were received")

    if result.processed_count != result.received_count:
        raise RuntimeError("Not all received candles were processed")

    if result.invalid_count != 0:
        raise RuntimeError("Import contains invalid candles")

    if result.correction_count != 0:
        raise RuntimeError("Unexpected historical corrections detected")

    # Select the previously observed count for this timeframe.
    baseline_count = _BASELINE_COUNTS[timeframe]

    print("\nBaseline comparison")
    print("-" * 65)

    print(f"Timeframe:               {timeframe.value}")
    print(f"Previous observed count: {baseline_count}")
    print(f"Actual received count:   {result.received_count}")

    if result.received_count == baseline_count:
        print("Baseline count: MATCH")

    else:
        # A changed count requires investigation, not automatic deletion.
        print("Baseline count: DIFFERENCE — investigate")

        raise RuntimeError(
            "Import committed, but the historical count "
            "differs from the verification baseline"
        )


def main() -> None:
    """Run a controlled live historical ingestion verification."""

    parser = argparse.ArgumentParser(
        description=("Verify MarketLens historical market data ingestion"),
    )

    parser.add_argument(
        "--expected-database",
        required=True,
        help="Expected local PostgreSQL database name",
    )

    parser.add_argument(
        "--execute",
        action="store_true",
        help="Retrieve and persist actual historical candles",
    )

    # Allow selection of any supported timeframe.
    parser.add_argument(
        "--timeframe",
        choices=[timeframe.value for timeframe in Timeframe],
        default=Timeframe.H1.value,
        help="Historical candle timeframe (default: H1)",
    )

    args = parser.parse_args()

    print("=" * 65)
    print("MarketLens AI — Live Market Data Ingestion Verification")
    print("=" * 65)

    try:
        settings = get_settings()

        session_factory = get_session_factory()

        # Verify the database before any external retrieval.
        database = _verify_database(
            session_factory,
            args.expected_database,
        )

        # Convert the CLI argument into the canonical timeframe enum.
        timeframe = Timeframe(args.timeframe)

        request = _build_request(timeframe)

        # Use the existing provider interface and concrete adapter.
        provider: MarketDataProvider = DukascopyProvider(settings)

        _print_request(
            request,
            database=database,
            provider_code=provider.provider_code,
            execute=args.execute,
        )

        # Preview mode does not retrieve or persist market data.
        if not args.execute:
            print("\nPreview: PASSED")
            print("No market data was retrieved or written.")
            print("Use --execute to start the historical ingestion.")

            return

        # Inject the real database factory and provider.
        service = MarketDataIngestionService(
            session_factory=session_factory,
            provider=provider,
        )

        print("\nStarting historical ingestion...")

        started_at = perf_counter()

        # Execute the complete production ingestion workflow.
        result = service.ingest(request)

        elapsed = perf_counter() - started_at

        _print_result(
            result,
            elapsed=elapsed,
        )

        _verify_result(
            result,
            timeframe=timeframe,
        )

        print("\nIngestion result verification: PASSED")

    except RuntimeError as error:
        # Report verification or configuration failures.
        print(f"\nVerification failed: {error}")

        raise SystemExit(1) from None

    except (MarketDataIngestionError, SQLAlchemyError) as error:
        # Do not expose raw SQL statements or connection parameters.
        print(f"\nIngestion failed or could not be confirmed: {type(error).__name__}")

        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
