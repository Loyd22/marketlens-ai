from datetime import datetime, timezone
from decimal import Decimal
from time import perf_counter

from app.core.config import get_settings
from app.market_data.adapters.dukascopy import DukascopyProvider
from app.market_data.contracts import (
    MarketDataRequest,
    ProviderCandle,
    QuoteType,
    Timeframe,
)
from app.market_data.exceptions import MarketDataProviderError
from app.market_data.provider import MarketDataProvider

# Reuse the historical range from our previous provider evaluation.
_START_TIME = datetime(2026, 11, 16, tzinfo=timezone.utc)
_END_TIME = datetime(2026, 11, 17, tzinfo=timezone.utc)


# Record previously observed BID candle counts for comparison.
_BASELINE_COUNTS: dict[Timeframe, int] = {
    Timeframe.M1: 1380,
    Timeframe.M5: 276,
    Timeframe.M15: 92,
    Timeframe.H1: 23,
    Timeframe.H4: 6,
    Timeframe.D1: 1,
}


def _require(condition: bool, message: str) -> None:
    """Raise an explicit error when a verification rule fails."""

    if not condition:
        raise RuntimeError(message)


def _validate_candles(
    candles: list[ProviderCandle],
    request: MarketDataRequest,
) -> None:
    """Verify the integrity of a retrieved historical candle batch."""

    # Require actual data for this previously observed trading period.
    _require(
        bool(candles),
        "No candles returned for the verification period",
    )

    timestamps = []

    for candle in candles:
        # Verify the canonical application contract.
        _require(
            isinstance(candle, ProviderCandle),
            "Unexpected candle type",
        )

        # Verify UTC-aware timestamps.
        _require(
            candle.open_time.tzinfo is timezone.utc,
            "Candle timestamp is not normalized to UTC",
        )

        # Enforce the requested historical boundaries.
        _require(
            request.start_time <= candle.open_time < request.end_time,
            "Candle timestamp is outside the requested range",
        )

        # Verify financial values use Decimal.
        prices = (
            candle.open,
            candle.high,
            candle.low,
            candle.close,
        )

        for price in prices:
            _require(
                isinstance(price, Decimal),
                "Candle price is not a Decimal",
            )

            _require(
                price.is_finite() and price > 0,
                "Candle contains an invalid price",
            )

        # Verify OHLC price relationships.
        _require(
            candle.high
            >= max(
                candle.open,
                candle.low,
                candle.close,
            ),
            "Invalid candle high",
        )

        _require(
            candle.low <= min(candle.open, candle.close),
            "Invalid candle low",
        )

        # Verify volume when available.
        if candle.volume is not None:
            _require(
                isinstance(candle.volume, Decimal),
                "Candle volume is not a Decimal",
            )

            _require(
                candle.volume.is_finite() and candle.volume >= 0,
                "Invalid candle volume",
            )

        # All periods in this historical sample should have ended.
        _require(
            candle.is_complete is True,
            "Unexpected incomplete historical candle",
        )

        timestamps.append(candle.open_time)

    # Verify chronological ordering.
    _require(
        timestamps == sorted(timestamps),
        "Candles are not chronologically ordered",
    )

    # Verify timestamp uniqueness.
    _require(
        len(timestamps) == len(set(timestamps)),
        "Duplicate candle timestamps detected",
    )


def _print_candle(
    label: str,
    candle: ProviderCandle,
) -> None:
    """Display a representative canonical candle."""

    print(f"\n{label}")
    print(f"  Open time:   {candle.open_time.isoformat()}")
    print(f"  Open:        {candle.open}")
    print(f"  High:        {candle.high}")
    print(f"  Low:         {candle.low}")
    print(f"  Close:       {candle.close}")
    print(f"  Volume:      {candle.volume}")
    print(f"  Is complete: {candle.is_complete}")


def _verify_request(
    provider: MarketDataProvider,
    timeframe: Timeframe,
    quote_type: QuoteType,
) -> None:
    """Retrieve and verify one historical market data request."""

    request = MarketDataRequest(
        instrument="XAU/USD",
        feed_code="default",
        timeframe=timeframe,
        quote_type=quote_type,
        start_time=_START_TIME,
        end_time=_END_TIME,
    )

    print("\n" + "=" * 65)
    print(f"Timeframe: {timeframe.value}")
    print(f"Quote type: {quote_type.value}")
    print(f"Start: {request.start_time.isoformat()}")
    print(f"End:   {request.end_time.isoformat()}")

    # Measure the actual retrieval duration.
    started_at = perf_counter()

    candles = provider.fetch_candles(request)

    elapsed = perf_counter() - started_at

    # Verify the retrieved canonical candle batch.
    _validate_candles(candles, request)

    print(f"\nCandles received: {len(candles)}")
    print(f"Retrieval time: {elapsed:.3f} seconds")

    # Compare BID results with our previous observations.
    if quote_type is QuoteType.BID:
        expected_count = _BASELINE_COUNTS[timeframe]

        print(f"Previous observed count: {expected_count}")

        if len(candles) == expected_count:
            print("Baseline count: MATCH")
        else:
            print("Baseline count: DIFFERENCE — investigate")

    # Display the first and last canonical candles.
    _print_candle("First candle:", candles[0])
    _print_candle("Last candle:", candles[-1])

    print("\nStructural verification: PASSED")


def main() -> None:
    """Run live verification through the MarketLens provider interface."""

    settings = get_settings()

    # Depend on the abstract interface rather than provider internals.
    provider: MarketDataProvider = DukascopyProvider(settings)

    print("=" * 65)
    print("MarketLens AI — Live Provider Verification")
    print("=" * 65)
    print(f"Provider: {provider.provider_code}")

    # Verify all supported BID timeframes and one ASK request.
    cases = [(timeframe, QuoteType.BID) for timeframe in Timeframe]

    cases.append((Timeframe.H1, QuoteType.ASK))

    passed = 0
    failed = 0

    for timeframe, quote_type in cases:
        try:
            _verify_request(
                provider=provider,
                timeframe=timeframe,
                quote_type=quote_type,
            )

            passed += 1

        except (MarketDataProviderError, RuntimeError) as exc:
            # Report the failure and stop further external requests.
            failed += 1

            print(f"\nVerification failed: {type(exc).__name__}")
            print(f"Message: {exc}")

            if exc.__cause__ is not None:
                print(
                    "Underlying cause:",
                    repr(exc.__cause__),
                )

            break

    not_run = len(cases) - passed - failed

    print("\n" + "=" * 65)
    print("Verification summary")
    print("=" * 65)
    print(f"Total planned scenarios: {len(cases)}")
    print(f"Passed:                  {passed}")
    print(f"Failed:                  {failed}")
    print(f"Not run:                 {not_run}")

    # Return a failing process exit code when verification fails.
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
