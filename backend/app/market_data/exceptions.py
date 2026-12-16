from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.market_data.ingestion_contracts import IngestionResult


class MarketDataProviderError(Exception):
    """Base exception for market data provider failures."""


class RetryableProviderError(MarketDataProviderError):
    """Represent a provider failure that may recover after a retry."""


class NonRetryableProviderError(MarketDataProviderError):
    """Represent a provider failure that should not be retried automatically."""


class ProviderTimeoutError(RetryableProviderError):
    """Indicate that a provider request exceeded its timeout."""


class ProviderConnectionError(RetryableProviderError):
    """Indicate a network connection failure during provider access."""


class ProviderUnavailableError(RetryableProviderError):
    """Indicate temporary provider unavailability."""


class ProviderRateLimitedError(ProviderUnavailableError):
    """Indicate that the provider has rejected requests due to rate limiting."""


class UnsupportedProviderRequestError(NonRetryableProviderError):
    """Indicate that the provider cannot support the requested data."""


class InvalidProviderResponseError(NonRetryableProviderError):
    """Indicate that the provider returned malformed or invalid data."""


# ============================================================
# Candle normalization exceptions
# ============================================================


class CandleNormalizationError(Exception):
    """Base exception for candle normalization failures."""


class InvalidCandleValueError(CandleNormalizationError):
    """Indicate an invalid financial value or normalization input."""


class CandlePrecisionLossError(CandleNormalizationError):
    """Indicate that storage would require numerical precision loss."""


class CandleNumericOverflowError(CandleNormalizationError):
    """Indicate that a value exceeds the supported storage capacity."""


class CandleTimestampAlignmentError(CandleNormalizationError):
    """Indicate that a timestamp violates its timeframe boundary."""


# ============================================================
# Market data ingestion exceptions
# ============================================================


class MarketDataIngestionError(Exception):
    """Base exception for market data ingestion failures."""


class MarketDataIdentityError(MarketDataIngestionError):
    """Indicate an unresolved or invalid market data identity."""


class InstrumentNotFoundError(MarketDataIdentityError):
    """Indicate that the requested instrument is not registered."""


class MarketDataSourceNotFoundError(MarketDataIdentityError):
    """Indicate that the provider is not registered."""


class MarketDataSeriesNotFoundError(MarketDataIdentityError):
    """Indicate that the requested market data series is not registered."""


class InactiveMarketDataIdentityError(MarketDataIdentityError):
    """Indicate that an instrument or provider is inactive."""


class ImportLifecycleError(MarketDataIngestionError):
    """Indicate an invalid import state or lifecycle operation."""


class ImportFinalizationError(MarketDataIngestionError):
    """Indicate that a reliable terminal import result could not be recorded."""


class PersistenceCommitUncertainError(ImportFinalizationError):
    """Indicate uncertainty after preparing a terminal persistence result."""

    def __init__(
        self,
        expected_result: IngestionResult,
    ) -> None:
        """Preserve the intended result for subsequent reconciliation."""

        self.expected_result = expected_result

        super().__init__(
            f"Could not confirm persistence commit "
            f"for import {expected_result.import_id}"
        )


class HistoricalExecutionOwnershipError(ImportLifecycleError):
    """Indicate that historical execution ownership is no longer valid."""


class HistoricalDownloaderBusyError(MarketDataIngestionError):
    """Indicate that another historical downloader holds the global lock."""


class HistoricalExecutionCoordinationError(MarketDataIngestionError):
    """Indicate that execution coordination cannot be confirmed."""


class ActiveHistoricalOperationConflictError(MarketDataIngestionError):
    """May existing active operation na sumasakop sa requested interval."""
