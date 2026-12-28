"""Shared identity rules para sa economic events."""

from datetime import date, datetime

from app.economic_context.contracts import (
    EconomicEventType,
)
from app.economic_context.exceptions import (
    InvalidEconomicContractError,
)


def build_us_monthly_event_key(
    event_type: EconomicEventType,
    reference_period: date,
) -> str:
    """Gumagawa ng permanenteng identity para sa monthly US event."""

    supported_types = {
        EconomicEventType.CPI_RELEASE,
        EconomicEventType.NFP_RELEASE,
    }

    if not isinstance(event_type, EconomicEventType):
        raise InvalidEconomicContractError("Invalid economic event type")

    if event_type not in supported_types:
        raise InvalidEconomicContractError("Unsupported monthly economic event type")

    if (
        not isinstance(reference_period, date)
        or isinstance(reference_period, datetime)
        or reference_period.day != 1
    ):
        raise InvalidEconomicContractError(
            "Reference period must be a month-start date"
        )

    return (
        f"us:{event_type.value}:"
        f"{reference_period.year:04d}-"
        f"{reference_period.month:02d}"
    )


def build_us_fomc_event_key(
    event_type: EconomicEventType,
    meeting_date: date,
) -> str:
    """Gumagawa ng identity para sa FOMC decision o statement."""

    supported_types = {
        EconomicEventType.FED_RATE_DECISION,
        EconomicEventType.FOMC_STATEMENT,
    }

    if not isinstance(event_type, EconomicEventType):
        raise InvalidEconomicContractError("Invalid FOMC event type")

    if event_type not in supported_types:
        raise InvalidEconomicContractError("Unsupported FOMC event type")

    if not isinstance(meeting_date, date) or isinstance(meeting_date, datetime):
        raise InvalidEconomicContractError("FOMC meeting date must be a date")

    return f"us:{event_type.value}:{meeting_date.isoformat()}"
