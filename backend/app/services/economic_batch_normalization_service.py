"""Normalization at validation ng economic provider batches."""

from dataclasses import replace
from datetime import datetime

from app.economic_context.contracts import (
    EconomicEventType,
    EconomicProvenance,
    EconomicTimestamp,
)
from app.economic_context.exceptions import (
    EconomicDataConflictError,
    InvalidEconomicContractError,
)
from app.economic_context.provider_contracts import (
    EconomicProviderBatch,
    ProviderObservationRecord,
)
from app.repositories.economic_persistence_utils import (
    build_event_version_payload,
    build_news_article_payload,
    build_observation_version_payload,
    calculate_content_hash,
    provenance_columns,
    validate_version_key,
)


class EconomicBatchNormalizationService:
    """Naghahanda ng validated provider batch bago ang persistence."""

    @staticmethod
    def _validate_timestamp(
        timestamp: EconomicTimestamp,
        retrieved_at: datetime,
        field_name: str,
    ) -> None:
        """Pigilan ang exact timestamps na nasa future ng retrieval."""

        value = timestamp.value

        # Ang unknown at date-only precision ay hindi babaguhin.
        if isinstance(value, datetime) and value > retrieved_at:
            raise InvalidEconomicContractError(
                f"{field_name} cannot be later than retrieval time."
            )

    def _validate_provenance(
        self,
        provenance: EconomicProvenance,
        provider_code: str,
    ) -> None:
        """Tiyaking valid at traceable ang source information."""

        if provenance.provider_code != provider_code:
            raise InvalidEconomicContractError(
                "Record provider does not match batch provider."
            )

        if provenance.source_url is None:
            raise InvalidEconomicContractError(
                "Economic provider record requires a source URL."
            )

        # I-reuse ang umiiral na database-compatible validation.
        provenance_columns(provenance)

        self._validate_timestamp(
            timestamp=provenance.published_at,
            retrieved_at=provenance.retrieved_at,
            field_name="Publication timestamp",
        )

        if (
            provenance.provider_seen_at is not None
            and provenance.provider_seen_at > provenance.retrieved_at
        ):
            raise InvalidEconomicContractError(
                "Provider seen time cannot exceed retrieval time."
            )

    @staticmethod
    def _validate_event_key(event_key: str) -> None:
        """Tiyaking kasya ang event identity sa database."""

        if not event_key.strip() or len(event_key) > 200:
            raise InvalidEconomicContractError("Invalid economic event key.")

    @staticmethod
    def _register_content(
        seen: dict[tuple[object, ...], str],
        identity: tuple[object, ...],
        content_hash: str,
    ) -> None:
        """Mag-detect ng parehong identity na may conflicting content."""

        existing_hash = seen.get(identity)

        if existing_hash is not None and existing_hash != content_hash:
            raise EconomicDataConflictError(
                "Provider batch contains conflicting record content."
            )

        seen[identity] = content_hash

    def normalize(
        self,
        batch: EconomicProviderBatch,
    ) -> EconomicProviderBatch:
        """I-validate at i-normalize ang buong provider batch."""

        if not isinstance(batch, EconomicProviderBatch):
            raise InvalidEconomicContractError("Expected an EconomicProviderBatch.")

        seen_content: dict[tuple[object, ...], str] = {}

        event_identities: dict[str, tuple[object, ...]] = {}

        monthly_event_keys: dict[tuple[object, ...], str] = {}

        normalized_observations: list[ProviderObservationRecord] = []

        # ====================================================
        # Economic event validation
        # ====================================================

        for record in batch.events:
            event = record.data

            self._validate_event_key(event.event_key)

            version_key = validate_version_key(record.version_key)

            self._validate_provenance(
                event.provenance,
                batch.provider_code,
            )

            if len(event.title) > 255:
                raise InvalidEconomicContractError(
                    "Economic event title exceeds storage limit."
                )

            # Future scheduled events ay valid.
            # Actual release timestamps lamang ang sinusuri.
            self._validate_timestamp(
                timestamp=event.released_at,
                retrieved_at=event.provenance.retrieved_at,
                field_name="Release timestamp",
            )

            stable_identity = (
                event.country,
                event.event_type,
                event.reference_period,
            )

            previous_identity = event_identities.setdefault(
                event.event_key,
                stable_identity,
            )

            if previous_identity != stable_identity:
                raise EconomicDataConflictError(
                    "Event key has conflicting stable identities."
                )

            # Isang unique monthly identity para sa CPI at NFP.
            if event.event_type in {
                EconomicEventType.CPI_RELEASE,
                EconomicEventType.NFP_RELEASE,
            }:
                previous_key = monthly_event_keys.setdefault(
                    stable_identity,
                    event.event_key,
                )

                if previous_key != event.event_key:
                    raise EconomicDataConflictError(
                        "Monthly event has multiple event keys."
                    )

            content_hash = calculate_content_hash(
                "economic_event_version",
                build_event_version_payload(event),
            )

            self._register_content(
                seen=seen_content,
                identity=(
                    "event",
                    event.event_key,
                    version_key,
                ),
                content_hash=content_hash,
            )

        # ====================================================
        # Economic observation validation
        # ====================================================

        for record in batch.observations:
            observation = record.data

            self._validate_event_key(observation.event_key)

            version_key = validate_version_key(record.version_key)

            self._validate_provenance(
                observation.provenance,
                batch.provider_code,
            )

            # I-normalize ang Decimal nang walang precision loss.
            payload = build_observation_version_payload(observation)

            normalized_observation = replace(
                observation,
                value=payload["value"],
            )

            content_hash = calculate_content_hash(
                "economic_observation_version",
                payload,
            )

            self._register_content(
                seen=seen_content,
                identity=(
                    "observation",
                    observation.event_key,
                    observation.indicator,
                    observation.value_type,
                    observation.reference_period,
                    version_key,
                ),
                content_hash=content_hash,
            )

            normalized_observations.append(
                replace(
                    record,
                    data=normalized_observation,
                )
            )

        # ====================================================
        # Economic news validation
        # ====================================================

        for record in batch.articles:
            article = record.data

            article_key = validate_version_key(record.article_key)

            self._validate_provenance(
                article.provenance,
                batch.provider_code,
            )

            content_hash = calculate_content_hash(
                "economic_news_article",
                build_news_article_payload(article),
            )

            self._register_content(
                seen=seen_content,
                identity=(
                    "news",
                    article_key,
                ),
                content_hash=content_hash,
            )

        # Panatilihin ang original provider metadata at warnings.
        return replace(
            batch,
            observations=tuple(normalized_observations),
        )
