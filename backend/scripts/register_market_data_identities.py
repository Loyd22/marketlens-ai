import argparse

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.database import get_session_factory
from app.market_data.contracts import QuoteType
from app.models.instrument import Instrument
from app.models.market_data_series import MarketDataSeries
from app.models.market_data_source import MarketDataSource
from app.repositories.instrument_repository import InstrumentRepository
from app.repositories.market_data_series_repository import (
    MarketDataSeriesRepository,
)
from app.repositories.market_data_source_repository import (
    MarketDataSourceRepository,
)

# Define the initial supported market data identity.
_SYMBOL = "XAU/USD"
_BASE_CURRENCY = "XAU"
_QUOTE_CURRENCY = "USD"
_DISPLAY_NAME = "Gold / US Dollar"

_SOURCE_CODE = "dukascopy"
_SOURCE_NAME = "Dukascopy"

_FEED_CODE = "default"
_QUOTE_TYPE = QuoteType.BID.value
_PRICE_UNIT = "USD"


def _verify_database(
    session: Session,
    expected_database: str,
) -> str:
    """Verify the actual database before registering identities."""

    actual_database = session.scalar(text("SELECT current_database()"))

    if actual_database != expected_database:
        raise RuntimeError(
            f"Database mismatch: expected {expected_database}, "
            f"connected to {actual_database}"
        )

    if actual_database != "marketlens":
        raise RuntimeError(
            "Identity registration is restricted to the marketlens application database"
        )

    return actual_database


def _register_instrument(
    session: Session,
) -> tuple[Instrument, bool]:
    """Create or validate the registered XAU/USD instrument."""

    repository = InstrumentRepository(session)

    instrument = repository.get_by_symbol(_SYMBOL)

    if instrument is not None:
        # Reject incompatible existing instrument metadata.
        if (
            instrument.base_currency != _BASE_CURRENCY
            or instrument.quote_currency != _QUOTE_CURRENCY
        ):
            raise RuntimeError("Existing instrument has incompatible currencies")

        # Do not silently reactivate disabled instruments.
        if not instrument.is_active:
            raise RuntimeError("Existing XAU/USD instrument is inactive")

        return instrument, False

    # Register a missing instrument.
    instrument = repository.add(
        symbol=_SYMBOL,
        base_currency=_BASE_CURRENCY,
        quote_currency=_QUOTE_CURRENCY,
        display_name=_DISPLAY_NAME,
    )

    return instrument, True


def _register_source(
    session: Session,
) -> tuple[MarketDataSource, bool]:
    """Create or validate the registered Dukascopy data source."""

    repository = MarketDataSourceRepository(session)

    source = repository.get_by_code(_SOURCE_CODE)

    if source is not None:
        # Do not silently reactivate disabled providers.
        if not source.is_active:
            raise RuntimeError("Existing Dukascopy data source is inactive")

        return source, False

    # Register the missing provider identity.
    source = repository.add(
        code=_SOURCE_CODE,
        name=_SOURCE_NAME,
        description=("Dukascopy historical market data provider"),
    )

    return source, True


def _register_series(
    session: Session,
    *,
    instrument_id: int,
    source_id: int,
) -> tuple[MarketDataSeries, bool]:
    """Create or validate the initial Dukascopy BID market series."""

    repository = MarketDataSeriesRepository(session)

    series = repository.get_by_identity(
        instrument_id=instrument_id,
        source_id=source_id,
        feed_code=_FEED_CODE,
        quote_type=_QUOTE_TYPE,
    )

    if series is not None:
        # Prevent reuse of a series with incompatible price units.
        if series.price_unit != _PRICE_UNIT:
            raise RuntimeError(
                "Existing market data series has an incompatible price unit"
            )

        return series, False

    # Register the missing market data series.
    series = repository.add(
        instrument_id=instrument_id,
        source_id=source_id,
        feed_code=_FEED_CODE,
        quote_type=_QUOTE_TYPE,
        price_unit=_PRICE_UNIT,
    )

    return series, True


def _registration_status(created: bool) -> str:
    """Describe whether an identity was created or reused."""

    return "CREATED" if created else "REUSED"


def main() -> None:
    """Register initial market data identities atomically."""

    parser = argparse.ArgumentParser(
        description="Register MarketLens AI market data identities",
    )

    parser.add_argument(
        "--expected-database",
        required=True,
        help="Expected PostgreSQL database name",
    )

    # Parse the arguments provided through the terminal.
    args = parser.parse_args()

    session_factory = get_session_factory()

    print("=" * 65)
    print("MarketLens AI — Market Data Identity Registration")
    print("=" * 65)

    try:
        # Own one transaction for all identity registration operations.
        with session_factory.begin() as session:
            database = _verify_database(
                session,
                args.expected_database,
            )

            instrument, instrument_created = _register_instrument(session)

            source, source_created = _register_source(session)

            series, series_created = _register_series(
                session,
                instrument_id=instrument.id,
                source_id=source.id,
            )

            # Capture generated identifiers before leaving the transaction.
            instrument_id = instrument.id
            source_id = source.id
            series_id = series.id

        # Report success only after the transaction commits.
        print(f"\nDatabase: {database}")

        print("\nInstrument")
        print(f"  ID:     {instrument_id}")
        print(f"  Symbol: {_SYMBOL}")
        print(f"  Status: {_registration_status(instrument_created)}")

        print("\nMarket data source")
        print(f"  ID:     {source_id}")
        print(f"  Code:   {_SOURCE_CODE}")
        print(f"  Status: {_registration_status(source_created)}")

        print("\nMarket data series")
        print(f"  ID:            {series_id}")
        print(f"  Instrument ID: {instrument_id}")
        print(f"  Source ID:     {source_id}")
        print(f"  Feed code:     {_FEED_CODE}")
        print(f"  Quote type:    {_QUOTE_TYPE}")
        print(f"  Price unit:    {_PRICE_UNIT}")
        print(f"  Status:        {_registration_status(series_created)}")

        print("\nIdentity registration: PASSED")

    except RuntimeError as error:
        # Report application validation failures.
        print(f"\nRegistration failed: {error}")

        raise SystemExit(1) from None

    except SQLAlchemyError as error:
        # Avoid exposing database credentials or SQL parameters.
        print(
            f"\nRegistration failed or could not be confirmed: {type(error).__name__}"
        )

        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
