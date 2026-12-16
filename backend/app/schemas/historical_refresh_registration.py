"""Validate bounded historical market-data refresh requests."""

from datetime import date, datetime, time, timezone
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.market_data.contracts import (
    MarketDataRequest,
    QuoteType,
    Timeframe,
)
from app.market_data.historical_ingestion_contracts import (
    HistoricalIngestionRequest,
)

MAX_REFRESH_DAYS = 7


class HistoricalRefreshRequest(BaseModel):
    """Accept an explicit series, timeframe, and UTC date interval."""

    model_config = ConfigDict(extra="forbid")

    series_id: int = Field(gt=0)
    timeframe: Timeframe
    start: date
    end: date

    @model_validator(mode="after")
    def validate_interval(self) -> Self:
        """Reject invalid, oversized, and future historical intervals."""

        # A Python datetime must not silently pass as a calendar date.
        if isinstance(self.start, datetime) or isinstance(self.end, datetime):
            raise ValueError("Use UTC calendar dates in YYYY-MM-DD format")

        if self.start >= self.end:
            raise ValueError("start must be earlier than end")

        if (self.end - self.start).days > MAX_REFRESH_DAYS:
            raise ValueError("Historical refresh cannot exceed 7 days")

        # The end date is exclusive. Do not request future intervals.
        if self.end > datetime.now(timezone.utc).date():
            raise ValueError("Historical refresh end date is in the future")

        return self

    def to_ingestion_request(self) -> HistoricalIngestionRequest:
        """Build the existing Phase 4 ingestion contract."""

        market_request = MarketDataRequest(
            instrument="XAU/USD",
            feed_code="default",
            timeframe=self.timeframe,
            quote_type=QuoteType.BID,
            start_time=datetime.combine(self.start, time.min, tzinfo=timezone.utc),
            end_time=datetime.combine(self.end, time.min, tzinfo=timezone.utc),
        )

        return HistoricalIngestionRequest(
            market_request=market_request,
            window_days=7,
            accept_correction=False,
            max_attempts_per_window=3,
            retry_base_delay_seconds=5,
            request_delay_seconds=2,
            retry_policy_version=1,
        )


class HistoricalRefreshRegisteredResponse(BaseModel):
    """Report a committed, pending operation without claiming execution."""

    model_config = ConfigDict(extra="forbid")

    operation_id: int = Field(gt=0)
    series_id: int = Field(gt=0)
    timeframe: Timeframe
    status: str = "pending"
    execution_started: bool = False
