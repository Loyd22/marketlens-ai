"""Persistence repository for economic observations."""

from datetime import date

from sqlalchemy import exists, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.economic_context.contracts import (
    EconomicEventType,
    EconomicIndicator,
    EconomicValueType,
)
from app.economic_context.contracts import (
    EconomicObservation as EconomicObservationContract,
)
from app.economic_context.exceptions import (
    EconomicDataConflictError,
    InvalidEconomicContractError,
)
from app.models.economic_context import (
    EconomicEvent,
    EconomicObservation,
    EconomicObservationVersion,
)
from app.repositories.economic_persistence_utils import (
    build_observation_version_payload,
    calculate_content_hash,
    require_import_source,
    validate_version_key,
)

# Mga indicator na pinapayagan para sa bawat economic event.
EVENT_INDICATORS = {
    EconomicEventType.CPI_RELEASE.value: frozenset(
        {
            EconomicIndicator.CPI_MOM,
            EconomicIndicator.CPI_YOY,
            EconomicIndicator.CORE_CPI_MOM,
            EconomicIndicator.CORE_CPI_YOY,
        }
    ),
    EconomicEventType.NFP_RELEASE.value: frozenset(
        {
            EconomicIndicator.NFP_CHANGE,
        }
    ),
    EconomicEventType.FED_RATE_DECISION.value: frozenset(
        {
            EconomicIndicator.FED_RATE_LOWER,
            EconomicIndicator.FED_RATE_UPPER,
        }
    ),
    EconomicEventType.FOMC_STATEMENT.value: frozenset(),
}


class EconomicObservationRepository:
    """Namamahala sa economic observations at kanilang versions."""

    def __init__(self, session: Session) -> None:
        """Tanggapin ang kasalukuyang database session."""

        self.session = session

    def get_by_id(
        self,
        observation_id: int,
    ) -> EconomicObservation | None:
        """Kunin ang observation gamit ang database ID."""

        return self.session.get(
            EconomicObservation,
            observation_id,
        )

    def get_by_identity(
        self,
        *,
        event_id: int,
        source_id: int,
        indicator: EconomicIndicator,
        value_type: EconomicValueType,
        reference_period: date | None,
    ) -> EconomicObservation | None:
        """Hanapin ang observation gamit ang natural identity."""

        statement = select(EconomicObservation).where(
            EconomicObservation.event_id == event_id,
            EconomicObservation.source_id == source_id,
            EconomicObservation.indicator == indicator.value,
            EconomicObservation.value_type == value_type.value,
            EconomicObservation.reference_period == reference_period,
        )

        return self.session.scalar(statement)

    def get_version_by_id(
        self,
        version_id: int,
    ) -> EconomicObservationVersion | None:
        """Kunin ang observation version gamit ang database ID."""

        return self.session.get(
            EconomicObservationVersion,
            version_id,
        )

    def get_version_by_key(
        self,
        observation_id: int,
        version_key: str,
    ) -> EconomicObservationVersion | None:
        """Hanapin ang partikular na observation version."""

        statement = select(EconomicObservationVersion).where(
            EconomicObservationVersion.observation_id == observation_id,
            EconomicObservationVersion.version_key == version_key,
        )

        return self.session.scalar(statement)

    def list_versions(
        self,
        observation_id: int,
        *,
        limit: int = 100,
    ) -> list[EconomicObservationVersion]:
        """Kunin ang stored history ng observation."""

        if limit < 1 or limit > 1000:
            raise ValueError("Limit must be between 1 and 1000.")

        statement = (
            select(EconomicObservationVersion)
            .where(EconomicObservationVersion.observation_id == observation_id)
            .order_by(
                EconomicObservationVersion.retrieved_at.desc(),
                EconomicObservationVersion.id.desc(),
            )
            .limit(limit)
        )

        return list(self.session.scalars(statement).all())

    def _validate_observation(
        self,
        event: EconomicEvent,
        observation: EconomicObservationContract,
    ) -> None:
        """Tiyaking tugma ang observation sa economic event."""

        if event.event_key != observation.event_key:
            raise InvalidEconomicContractError("Observation event key does not match.")

        allowed_indicators = EVENT_INDICATORS.get(
            event.event_type,
            frozenset(),
        )

        if observation.indicator not in allowed_indicators:
            raise InvalidEconomicContractError(
                "Indicator is not valid for this economic event."
            )

        if event.event_type in {
            EconomicEventType.CPI_RELEASE.value,
            EconomicEventType.NFP_RELEASE.value,
        }:
            if event.reference_period is None or observation.reference_period is None:
                raise InvalidEconomicContractError(
                    "Monthly observations require a reference period."
                )

            if observation.value_type == EconomicValueType.PREVIOUS:
                if observation.reference_period >= event.reference_period:
                    raise InvalidEconomicContractError(
                        "Previous values require an earlier period."
                    )

            elif observation.reference_period != event.reference_period:
                raise InvalidEconomicContractError(
                    "Observation reference period does not match its event."
                )

    def _get_or_create_identity(
        self,
        *,
        event_id: int,
        source_id: int,
        observation: EconomicObservationContract,
    ) -> tuple[EconomicObservation, bool]:
        """Gumawa o kunin ang permanent observation identity."""

        statement = (
            insert(EconomicObservation)
            .values(
                event_id=event_id,
                source_id=source_id,
                indicator=observation.indicator.value,
                value_type=observation.value_type.value,
                reference_period=observation.reference_period,
            )
            .on_conflict_do_nothing(constraint="uq_economic_observations_identity")
            .returning(EconomicObservation.id)
        )

        inserted_id = self.session.scalar(statement)

        if inserted_id is not None:
            existing = self.get_by_id(inserted_id)

            if existing is None:
                raise RuntimeError("Inserted observation could not be loaded.")

            return existing, True

        existing = self.get_by_identity(
            event_id=event_id,
            source_id=source_id,
            indicator=observation.indicator,
            value_type=observation.value_type,
            reference_period=observation.reference_period,
        )

        if existing is None:
            raise EconomicDataConflictError(
                "Conflicting observation could not be loaded."
            )

        return existing, False

    def append_version(
        self,
        *,
        event_id: int,
        source_id: int,
        import_attempt_id: int,
        version_key: str,
        observation: EconomicObservationContract,
    ) -> tuple[EconomicObservationVersion, bool]:
        """Magdagdag ng observation value nang walang overwrite."""

        version_key = validate_version_key(version_key)

        event = self.session.get(
            EconomicEvent,
            event_id,
        )

        if event is None:
            raise InvalidEconomicContractError("Economic event does not exist.")

        self._validate_observation(
            event,
            observation,
        )

        require_import_source(
            self.session,
            source_id=source_id,
            import_attempt_id=import_attempt_id,
            provider_code=observation.provenance.provider_code,
            allowed_capabilities=frozenset({"observations"}),
        )

        # Gamitin ang shared validated observation payload.
        payload = build_observation_version_payload(observation)

        content_hash = calculate_content_hash(
            "economic_observation_version",
            payload,
        )

        identity, _ = self._get_or_create_identity(
            event_id=event_id,
            source_id=source_id,
            observation=observation,
        )

        statement = (
            insert(EconomicObservationVersion)
            .values(
                observation_id=identity.id,
                import_attempt_id=import_attempt_id,
                version_key=version_key,
                content_hash=content_hash,
                **payload,
            )
            .on_conflict_do_nothing(
                constraint="uq_economic_observation_versions_identity"
            )
            .returning(EconomicObservationVersion.id)
        )

        inserted_id = self.session.scalar(statement)

        if inserted_id is not None:
            inserted = self.get_version_by_id(inserted_id)

            if inserted is None:
                raise RuntimeError("Inserted observation version could not be loaded.")

            return inserted, True

        existing = self.get_version_by_key(
            identity.id,
            version_key,
        )

        if existing is None:
            raise EconomicDataConflictError(
                "Conflicting observation version could not be loaded."
            )

        if existing.content_hash != content_hash:
            raise EconomicDataConflictError(
                "Observation version key already exists with different content."
            )

        return existing, False

    def has_other_version(
        self,
        *,
        observation_id: int,
        excluded_version_id: int,
    ) -> bool:
        """Alamin kung may ibang stored version ang observation."""

        statement = select(
            exists().where(
                EconomicObservationVersion.observation_id == observation_id,
                EconomicObservationVersion.id != excluded_version_id,
            )
        )

        return bool(self.session.scalar(statement))
