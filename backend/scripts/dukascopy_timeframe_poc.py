from datetime import datetime, timezone
from time import perf_counter

import dukascopy_python as duka
from dukascopy_python import instruments

# Map MarketLens timeframes to Dukascopy parameters.
TIMEFRAMES = {
    "M1": (duka.TimeUnit.MINUTE, 1),
    "M5": (duka.TimeUnit.MINUTE, 5),
    "M15": (duka.TimeUnit.MINUTE, 15),
    "H1": (duka.TimeUnit.HOUR, 1),
    "H4": (duka.TimeUnit.HOUR, 4),
    "D1": (duka.TimeUnit.DAY, 1),
}


def evaluate_timeframe(
    timeframe: str,
    time_unit: duka.TimeUnit,
    interval: int,
    start: datetime,
    end: datetime,
) -> None:
    """Retrieve and inspect candles for a single timeframe."""

    started = perf_counter()

    try:
        # Retrieve historical bid candles.
        candles = list(
            duka.fetch_candles(
                instrument=instruments.I_XAU_USD,
                interval=interval,
                time_unit=time_unit,
                offer_side=duka.OfferSide.BID,
                start=start,
                end=end,
                version=1,
            )
        )

        elapsed = perf_counter() - started

        print(f"\n===== {timeframe} =====")
        print(f"Candle count: {len(candles)}")
        print(f"Duration: {elapsed:.2f} seconds")

        if not candles:
            print("Status: EMPTY")
            return

        # Check timestamp uniqueness, ordering, and boundaries.
        timestamps = [candle.timestamp for candle in candles]

        print(f"First candle: {timestamps[0]}")
        print(f"Last candle: {timestamps[-1]}")
        print(f"Unique: {len(set(timestamps)) == len(timestamps)}")
        print(f"Sorted: {timestamps == sorted(timestamps)}")
        print(f"Within range: {all(start <= ts < end for ts in timestamps)}")

        # Display sample candles for further inspection.
        for candle in candles[:3]:
            print(
                f"{candle.timestamp} | "
                f"O: {candle.open} | "
                f"H: {candle.high} | "
                f"L: {candle.low} | "
                f"C: {candle.close} | "
                f"V: {candle.volume}"
            )

        print("Status: RETRIEVED")

    except Exception as exc:
        # Record the error and continue evaluating other timeframes.
        print(f"\n===== {timeframe} =====")
        print("Status: FAILED")
        print(f"Error: {type(exc).__name__}: {exc}")


def main() -> None:
    """Evaluate all six MarketLens timeframes."""

    # Use the same historical day as our first experiment.
    start = datetime(2026, 11, 16, tzinfo=timezone.utc)
    end = datetime(2026, 11, 17, tzinfo=timezone.utc)

    for timeframe, (time_unit, interval) in TIMEFRAMES.items():
        evaluate_timeframe(
            timeframe=timeframe,
            time_unit=time_unit,
            interval=interval,
            start=start,
            end=end,
        )


if __name__ == "__main__":
    main()
