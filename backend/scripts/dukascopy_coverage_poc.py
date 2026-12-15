from collections import Counter
from datetime import datetime, timezone
from itertools import islice
from time import perf_counter

import dukascopy_python as duka
from dukascopy_python import instruments


def evaluate_coverage(
    name: str,
    time_unit: duka.TimeUnit,
    start: datetime,
    end: datetime,
    max_records: int,
) -> None:
    """Evaluate historical coverage and retrieval performance."""

    print(f"\n===== {name} =====")
    print(f"Requested start: {start}")
    print(f"Requested end: {end}")

    started = perf_counter()

    try:
        # Request historical XAU/USD bid candles.
        records = duka.fetch_candles(
            instrument=instruments.I_XAU_USD,
            interval=1,
            time_unit=time_unit,
            offer_side=duka.OfferSide.BID,
            start=start,
            end=end,
            version=1,
        )

        # Bound the number of records materialized during the experiment.
        candles = list(islice(records, max_records + 1))

        elapsed = perf_counter() - started

        if len(candles) > max_records:
            print("Status: FAILED — record limit exceeded")
            return

        print(f"Duration: {elapsed:.2f} seconds")
        print(f"Candle count: {len(candles)}")

        if not candles:
            print("Status: EMPTY")
            return

        timestamps = [candle.timestamp for candle in candles]

        # Validate timestamp uniqueness, ordering, and range.
        unique = len(set(timestamps)) == len(timestamps)
        sorted_correctly = timestamps == sorted(timestamps)
        within_range = all(start <= ts < end for ts in timestamps)

        print(f"First candle: {timestamps[0]}")
        print(f"Last candle: {timestamps[-1]}")
        print(f"Unique: {unique}")
        print(f"Sorted: {sorted_correctly}")
        print(f"Within range: {within_range}")

        # Summarize daily candles by year, or minute candles by date.
        if time_unit == duka.TimeUnit.DAY:
            counts = Counter(ts.year for ts in timestamps)
        else:
            counts = Counter(ts.date() for ts in timestamps)

        print("\nCoverage breakdown:")

        for period, count in sorted(counts.items()):
            print(f"{period}: {count} candles")

        if unique and sorted_correctly and within_range:
            print("Status: RETRIEVED")
        else:
            print("Status: FAILED — timestamp validation")

    except Exception as exc:
        # Report failures without preventing subsequent experiments.
        print("Status: FAILED")
        print(f"Error: {type(exc).__name__}: {exc}")


def main() -> None:
    """Run three bounded historical coverage experiments."""

    # Experiment A: Five years of daily historical candles.
    evaluate_coverage(
        name="Five-year D1 coverage",
        time_unit=duka.TimeUnit.DAY,
        start=datetime(2021, 11, 16, tzinfo=timezone.utc),
        end=datetime(2026, 11, 17, tzinfo=timezone.utc),
        max_records=2000,
    )

    # Experiment B: Historical minute-level coverage.
    evaluate_coverage(
        name="Historical M1 coverage — 2021",
        time_unit=duka.TimeUnit.MINUTE,
        start=datetime(2021, 11, 16, tzinfo=timezone.utc),
        end=datetime(2021, 11, 17, tzinfo=timezone.utc),
        max_records=1440,
    )

    # Experiment C: A larger minute-level download.
    evaluate_coverage(
        name="One-week M1 download",
        time_unit=duka.TimeUnit.MINUTE,
        start=datetime(2026, 11, 9, tzinfo=timezone.utc),
        end=datetime(2026, 11, 16, tzinfo=timezone.utc),
        max_records=10080,
    )


if __name__ == "__main__":
    main()
