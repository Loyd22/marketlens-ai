"""Persistence repository for economic event versions."""

from sqlalchemy import exists, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.economic_context.contracts import (
    EconomicEvent as EconomicEventContract,
)
from app.economic_context.exceptions import (
    EconomicDataConflictError,
    InvalidEconomicContractError,
)
from app.models.economic_context import (
    EconomicEvent,
    EconomicEventVersion,
)
from app.repositories.economic_persistence_utils import (
    build_event_version_payload,
    calculate_content_hash,
    require_import_source,
    validate_version_key,
)


class EconomicEventVersionRepository:
    """Namamahala sa historical versions ng economic events."""

    def __init__(self, session: Session) -> None:
        """Tanggapin ang kasalukuyang database session."""

        self.session = session

    def get_by_id(
        self,
        version_id: int,
    ) -> EconomicEventVersion | None:
        """Kunin ang event version gamit ang database ID."""

        return self.session.get(
            EconomicEventVersion,
            version_id,
        )

    def get_by_key(
        self,
        event_id: int,
        source_id: int,
        version_key: str,
    ) -> EconomicEventVersion | None:
        """Hanapin ang isang partikular na event version."""

        statement = select(EconomicEventVersion).where(
            EconomicEventVersion.event_id == event_id,
            EconomicEventVersion.source_id == source_id,
            EconomicEventVersion.version_key == version_key,
        )

        return self.session.scalar(statement)

    def list_versions(
        self,
        event_id: int,
        *,
        limit: int = 100,
    ) -> list[EconomicEventVersion]:
        """Kunin ang stored versions ng economic event."""

        if limit < 1 or limit > 1000:
            raise ValueError("Limit must be between 1 and 1000.")

        statement = (
            select(EconomicEventVersion)
            .where(EconomicEventVersion.event_id == event_id)
            .order_by(
                EconomicEventVersion.retrieved_at.desc(),
                EconomicEventVersion.id.desc(),
            )
            .limit(limit)
        )

        return list(self.session.scalars(statement).all())

    def append_version(
        self,
        *,
        event_id: int,
        source_id: int,
        import_attempt_id: int,
        version_key: str,
        event: EconomicEventContract,
    ) -> tuple[EconomicEventVersion, bool]:
        """Magdagdag ng event version nang walang overwrite."""

        version_key = validate_version_key(version_key)

        stored_event = self.session.get(
            EconomicEvent,
            event_id,
        )

        if stored_event is None:
            raise InvalidEconomicContractError("Economic event does not exist.")

        if (
            stored_event.event_key != event.event_key
            or stored_event.event_type != event.event_type.value
            or stored_event.country != event.country.value
            or stored_event.reference_period != event.reference_period
        ):
            raise EconomicDataConflictError("Economic event identity does not match.")

        if len(event.title) > 255:
            raise InvalidEconomicContractError(
                "Economic event title exceeds 255 characters."
            )

        require_import_source(
            self.session,
            source_id=source_id,
            import_attempt_id=import_attempt_id,
            provider_code=event.provenance.provider_code,
            allowed_capabilities=frozenset({"calendar", "observations"}),
        )

        payload = build_event_version_payload(event)

        content_hash = calculate_content_hash(
            "economic_event_version",
            payload,
        )

        statement = (
            insert(EconomicEventVersion)
            .values(
                event_id=event_id,
                source_id=source_id,
                import_attempt_id=import_attempt_id,
                version_key=version_key,
                content_hash=content_hash,
                **payload,
            )
            .on_conflict_do_nothing(constraint="uq_economic_event_versions_identity")
            .returning(EconomicEventVersion.id)
        )

        inserted_id = self.session.scalar(statement)

        if inserted_id is not None:
            inserted = self.get_by_id(inserted_id)

            if inserted is None:
                raise RuntimeError("Inserted event version could not be loaded.")

            return inserted, True

        existing = self.get_by_key(
            event_id,
            source_id,
            version_key,
        )

        if existing is None:
            raise EconomicDataConflictError(
                "Conflicting event version could not be loaded."
            )

        if existing.content_hash != content_hash:
            raise EconomicDataConflictError(
                "Event version key already exists with different content."
            )

        return existing, False

    def has_other_version(
        self,
        *,
        event_id: int,
        source_id: int,
        excluded_version_id: int,
    ) -> bool:
        """Alamin kung may ibang stored version ang event at source."""

        statement = select(
            exists().where(
                EconomicEventVersion.event_id == event_id,
                EconomicEventVersion.source_id == source_id,
                EconomicEventVersion.id != excluded_version_id,
            )
        )

        return bool(self.session.scalar(statement))
