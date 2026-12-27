"""Persistence operations para sa economic event identities."""

from datetime import date

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.economic_context.contracts import (
    EconomicCountry,
    EconomicEventType,
)
from app.economic_context.contracts import (
    EconomicEvent as EconomicEventContract,
)
from app.economic_context.exceptions import (
    EconomicDataConflictError,
    InvalidEconomicContractError,
)
from app.models.economic_context import EconomicEvent


class EconomicEventRepository:
    """Namamahala sa stable economic event identities."""

    def __init__(self, session: Session) -> None:
        """Tinatanggap ang caller-controlled database session."""

        self.session = session

    def get_by_id(
        self,
        event_id: int,
    ) -> EconomicEvent | None:
        """Hinahanap ang event gamit ang primary key."""

        return self.session.get(
            EconomicEvent,
            event_id,
        )

    def get_by_key(
        self,
        event_key: str,
    ) -> EconomicEvent | None:
        """Hinahanap ang event gamit ang stable event key."""

        statement = select(EconomicEvent).where(EconomicEvent.event_key == event_key)

        return self.session.scalar(statement)

    def get_monthly_event(
        self,
        *,
        country: EconomicCountry,
        event_type: EconomicEventType,
        reference_period: date,
    ) -> EconomicEvent | None:
        """Hinahanap ang unique monthly economic release."""

        if not isinstance(country, EconomicCountry):
            raise InvalidEconomicContractError("Unsupported economic country")

        if event_type not in (
            EconomicEventType.CPI_RELEASE,
            EconomicEventType.NFP_RELEASE,
        ) or not isinstance(event_type, EconomicEventType):
            raise InvalidEconomicContractError(
                "Event type must be a supported monthly release"
            )

        if type(reference_period) is not date or reference_period.day != 1:
            raise InvalidEconomicContractError(
                "Reference period must be a month-start date"
            )

        statement = select(EconomicEvent).where(
            EconomicEvent.country == country.value,
            EconomicEvent.event_type == event_type.value,
            EconomicEvent.reference_period == reference_period,
        )

        return self.session.scalar(statement)

    def get_or_create(
        self,
        event: EconomicEventContract,
    ) -> tuple[EconomicEvent, bool]:
        """Gumagawa o kumukuha ng stable economic event identity."""

        # Sinisigurong validated domain contract ang input.
        if not isinstance(event, EconomicEventContract):
            raise InvalidEconomicContractError("Expected an EconomicEvent contract")

        if len(event.event_key) > 200:
            raise InvalidEconomicContractError(
                "Economic event key exceeds maximum length"
            )

        # Stable identity lamang ang iniimbak sa table na ito.
        statement = (
            pg_insert(EconomicEvent)
            .values(
                event_key=event.event_key,
                event_type=event.event_type.value,
                country=event.country.value,
                reference_period=event.reference_period,
            )
            .on_conflict_do_nothing()
            .returning(EconomicEvent.id)
        )

        inserted_id = self.session.scalar(statement)

        if inserted_id is not None:
            record = self.get_by_id(inserted_id)

            if record is None:
                raise RuntimeError("Inserted economic event could not be loaded")

            return record, True

        # Kinukuha ang existing identity pagkatapos ng conflict.
        existing = self.get_by_key(event.event_key)

        if existing is not None:
            self._validate_existing_identity(
                existing=existing,
                event=event,
            )

            return existing, False

        # Tinutukoy kung ibang key ang gumagamit ng monthly identity.
        if (
            event.event_type
            in (
                EconomicEventType.CPI_RELEASE,
                EconomicEventType.NFP_RELEASE,
            )
            and event.reference_period is not None
        ):
            monthly_event = self.get_monthly_event(
                country=event.country,
                event_type=event.event_type,
                reference_period=event.reference_period,
            )

            if monthly_event is not None:
                raise EconomicDataConflictError(
                    "Monthly economic event already exists with a different event key"
                )

        raise EconomicDataConflictError(
            "Economic event identity conflict could not be resolved"
        )

    @staticmethod
    def _validate_existing_identity(
        *,
        existing: EconomicEvent,
        event: EconomicEventContract,
    ) -> None:
        """Sinisigurong hindi nagbabago ang stable event identity."""

        if (
            existing.event_type != event.event_type.value
            or existing.country != event.country.value
            or existing.reference_period != event.reference_period
        ):
            raise EconomicDataConflictError(
                "Economic event key already exists with a different identity"
            )
