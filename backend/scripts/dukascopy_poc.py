from datetime import datetime, timezone

import dukascopy_python as duka
from dukascopy_python import instruments


def main() -> None:
    """Retrieve and inspect historical XAU/USD candles."""

    # Resolve the gold instrument from the installed library.
    instrument = getattr(instruments, "I_XAU_USD", None)

    if instrument is None:
        raise RuntimeError("XAU/USD instrument constant not found")

    # Define the historical date range in UTC.
    start = datetime(2026, 11, 16, tzinfo=timezone.utc)
    end = datetime(2026, 11, 17, tzinfo=timezone.utc)

    # Retrieve historical one-hour bid candles.
    candles = list(
        duka.fetch_candles(
            instrument=instrument,
            interval=1,
            time_unit=duka.TimeUnit.HOUR,
            offer_side=duka.OfferSide.BID,
            start=start,
            end=end,
            version=1,
        )
    )

    # Display the request summary.
    print(f"Instrument: {instrument}")
    print(f"Start: {start}")
    print(f"End: {end}")
    print(f"Total candles: {len(candles)}")

    if not candles:
        print("No historical candles returned.")
        return

    # Display every candle for inspection.
    for candle in candles:
        print(
            f"Time: {candle.timestamp} | "
            f"O: {candle.open} | "
            f"H: {candle.high} | "
            f"L: {candle.low} | "
            f"C: {candle.close} | "
            f"Volume: {candle.volume}"
        )

    # Inspect the data types returned by the provider.
    sample = candles[0]

    print("\nData types:")
    print(f"Timestamp: {type(sample.timestamp).__name__}")
    print(f"Timezone: {sample.timestamp.tzinfo}")
    print(f"Open: {type(sample.open).__name__}")
    print(f"High: {type(sample.high).__name__}")
    print(f"Low: {type(sample.low).__name__}")
    print(f"Close: {type(sample.close).__name__}")
    print(f"Volume: {type(sample.volume).__name__}")

    print(f"\nFirst candle: {candles[0].timestamp}")
    print(f"Last candle: {candles[-1].timestamp}")


if __name__ == "__main__":
    main()
