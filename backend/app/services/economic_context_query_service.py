"""Application service for read-only economic research queries."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime
from urllib.parse import urlsplit

from pydantic import ValidationError
from sqlalchemy.orm import Session, sessionmaker

from app.core.database import read_only_snapshot
from app.economic_context.contracts import (
    EconomicIndicator,
    EconomicValueType,
    get_indicator_unit,
)
from app.economic_context.exceptions import (
    InvalidEconomicContractError,
)
from app.economic_context.provider_contracts import (
    EconomicProviderCapability,
)
from app.economic_context.provider_registry import (
    EconomicProviderRegistry,
)
from app.models.economic_context import (
    EconomicEvent,
    EconomicEventVersion,
    EconomicNewsArticle,
    EconomicObservationVersion,
    EconomicSource,
)
from app.repositories.economic_context_query_repository import (
    EconomicCapabilityHistory,
    EconomicContextQueryRepository,
    EconomicQueryPage,
)
from app.schemas.economic_context_query import (
    MAX_DATABASE_ID,
    EconomicEventDetailResponse,
    EconomicEventIdentityResponse,
    EconomicEventsQuery,
    EconomicEventsResponse,
    EconomicEventVersionResponse,
    EconomicEventVersionsQuery,
    EconomicEventVersionsResponse,
    EconomicNewsArticleResponse,
    EconomicNewsQuery,
    EconomicNewsResponse,
    EconomicObservationGroupResponse,
    EconomicObservationVersionResponse,
    EconomicObservationVersionsResponse,
    EconomicPaginationQuery,
    EconomicPaginationResponse,
    EconomicProvenanceResponse,
    EconomicSourceFreshnessResponse,
    EconomicSourceResponse,
    EconomicSourcesResponse,
    EconomicTimestampResponse,
)
from app.services.economic_source_initialization_service import (
    OFFICIAL_ECONOMIC_SOURCES,
)

# ============================================================
# Application exceptions
# ============================================================


class EconomicEventNotFoundError(LookupError):
    """Error kapag walang existing economic event."""


class EconomicObservationNotFoundError(LookupError):
    """Error kapag walang existing observation identity."""


class InvalidStoredEconomicDataError(RuntimeError):
    """Error kapag invalid ang retrieved economic evidence."""


# ============================================================
# Economic context query service
# ============================================================


class EconomicContextQueryService:
    """Namamahala sa consistent economic evidence retrieval."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        registry: EconomicProviderRegistry,
    ) -> None:
        """Ihanda ang database factory at provider metadata."""

        self._session_factory = session_factory

        self._registry = registry

    # ========================================================
    # Shared application helpers
    # ========================================================

    @contextmanager
    def _snapshot(
        self,
    ) -> Iterator[tuple[EconomicContextQueryRepository, datetime]]:
        """Gumamit ng consistent at read-only database snapshot."""

        try:
            with read_only_snapshot(self._session_factory) as session:
                repository = EconomicContextQueryRepository(session)

                snapshot_at = repository.get_snapshot_at()

                yield repository, snapshot_at

        except (ValidationError, ValueError) as error:
            # Huwag ilabas ang invalid stored values sa API.
            raise InvalidStoredEconomicDataError(
                "Stored economic evidence is invalid."
            ) from error

    @staticmethod
    def _validate_id(
        identifier: int,
    ) -> None:
        """Tiyaking valid ang economic database identifier."""

        if type(identifier) is not int or not 1 <= identifier <= MAX_DATABASE_ID:
            raise InvalidEconomicContractError("Invalid economic database identifier.")

    @staticmethod
    def _public_url(
        value: str | None,
    ) -> str | None:
        """Tiyaking ligtas ang URL scheme bago ibalik sa client."""

        if value is None:
            return None

        parsed = urlsplit(value)

        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or any(character.isspace() for character in value)
        ):
            raise InvalidStoredEconomicDataError(
                "Stored economic source URL is invalid."
            )

        return value

    @staticmethod
    def _pagination(
        page: EconomicQueryPage,
        query: EconomicPaginationQuery,
    ) -> EconomicPaginationResponse:
        """I-convert ang repository pagination metadata."""

        return EconomicPaginationResponse(
            limit=query.limit,
            offset=query.offset,
            has_more=page.has_more,
        )

    # ========================================================
    # Provenance mapping
    # ========================================================

    def _provenance(
        self,
        record: (
            EconomicEventVersion | EconomicObservationVersion | EconomicNewsArticle
        ),
        *,
        provider_code: str,
    ) -> EconomicProvenanceResponse:
        """I-convert ang stored source at retrieval metadata."""

        return EconomicProvenanceResponse(
            provider_code=provider_code,
            publisher=record.publisher,
            source_url=self._public_url(record.source_url),
            external_id=record.external_id,
            source_version=record.source_version,
            published=EconomicTimestampResponse(
                at=record.published_at,
                date=record.published_date,
                precision=record.published_precision,
            ),
            provider_seen_at=record.provider_seen_at,
            retrieved_at=record.retrieved_at,
            import_attempt_id=record.import_attempt_id,
            content_hash=record.content_hash,
        )

    # ========================================================
    # Economic event mapping
    # ========================================================

    @staticmethod
    def _event_identity(
        event: EconomicEvent,
    ) -> EconomicEventIdentityResponse:
        """I-convert ang stable event identity sa API schema."""

        return EconomicEventIdentityResponse(
            event_id=event.id,
            event_key=event.event_key,
            event_type=event.event_type,
            country=event.country,
            reference_period=event.reference_period,
        )

    def _event_version(
        self,
        version: EconomicEventVersion,
    ) -> EconomicEventVersionResponse:
        """I-convert ang isang stored event version."""

        identity = self._event_identity(version.event)

        return EconomicEventVersionResponse(
            **identity.model_dump(),
            version_id=version.id,
            version_key=version.version_key,
            title=version.title,
            status=version.status,
            scheduled=EconomicTimestampResponse(
                at=version.scheduled_at,
                date=version.scheduled_date,
                precision=version.scheduled_precision,
            ),
            released=EconomicTimestampResponse(
                at=version.released_at,
                date=version.released_date,
                precision=version.released_precision,
            ),
            provenance=self._provenance(
                version,
                provider_code=version.source.code,
            ),
        )

    # ========================================================
    # Economic observation mapping
    # ========================================================

    def _observation_version(
        self,
        version: EconomicObservationVersion,
    ) -> EconomicObservationVersionResponse:
        """I-convert ang exact numerical economic observation."""

        observation = version.observation

        indicator = EconomicIndicator(observation.indicator)

        return EconomicObservationVersionResponse(
            observation_id=observation.id,
            version_id=version.id,
            event_id=observation.event_id,
            version_key=version.version_key,
            indicator=indicator,
            value_type=observation.value_type,
            value=version.value,
            unit=get_indicator_unit(indicator),
            reference_period=observation.reference_period,
            provenance=self._provenance(
                version,
                provider_code=observation.source.code,
            ),
        )

    def _group_observations(
        self,
        versions: tuple[EconomicObservationVersion, ...],
    ) -> list[EconomicObservationGroupResponse]:
        """Pagsamahin ang observations nang hindi naghahalo ng sources."""

        groups: dict[
            tuple[
                int,
                str,
                EconomicIndicator,
                date | None,
            ],
            dict[
                EconomicValueType,
                EconomicObservationVersionResponse,
            ],
        ] = {}

        for version in versions:
            response = self._observation_version(version)

            # Panatilihing hiwalay ang bawat source at reference period.
            key = (
                response.event_id,
                response.provenance.provider_code,
                response.indicator,
                response.reference_period,
            )

            values = groups.setdefault(
                key,
                {},
            )

            if response.value_type in values:
                raise InvalidStoredEconomicDataError(
                    "Duplicate latest economic observation."
                )

            values[response.value_type] = response

        results: list[EconomicObservationGroupResponse] = []

        for key, values in groups.items():
            (
                event_id,
                provider_code,
                indicator,
                reference_period,
            ) = key

            results.append(
                EconomicObservationGroupResponse(
                    event_id=event_id,
                    provider_code=provider_code,
                    indicator=indicator,
                    unit=get_indicator_unit(indicator),
                    reference_period=reference_period,
                    actual=values.get(EconomicValueType.ACTUAL),
                    forecast=values.get(EconomicValueType.FORECAST),
                    previous=values.get(EconomicValueType.PREVIOUS),
                )
            )

        return results

    # ========================================================
    # Economic event queries
    # ========================================================

    def list_events(
        self,
        query: EconomicEventsQuery,
    ) -> EconomicEventsResponse:
        """Kunin ang validated economic calendar page."""

        with self._snapshot() as (
            repository,
            snapshot_at,
        ):
            page = repository.list_events(
                start_date=query.start_date,
                end_date=query.end_date,
                event_type=query.event_type,
                status=query.status,
                provider_code=query.provider_code,
                limit=query.limit,
                offset=query.offset,
            )

            return EconomicEventsResponse(
                snapshot_at=snapshot_at,
                pagination=self._pagination(
                    page,
                    query,
                ),
                items=[self._event_version(version) for version in page.items],
            )

    def get_event_detail(
        self,
        event_id: int,
        *,
        provider_code: str | None = None,
    ) -> EconomicEventDetailResponse:
        """Kunin ang event at lahat ng available current observations."""

        self._validate_id(event_id)

        with self._snapshot() as (
            repository,
            snapshot_at,
        ):
            event = repository.get_event(event_id)

            if event is None:
                raise EconomicEventNotFoundError("Economic event not found.")

            event_versions = repository.list_latest_event_versions(
                event_id,
                provider_code=provider_code,
            )

            observation_versions = repository.list_latest_observation_versions(
                event_id,
                provider_code=provider_code,
            )

            identity = self._event_identity(event)

            # Lahat ng queries ay mula sa parehong snapshot.
            return EconomicEventDetailResponse(
                **identity.model_dump(),
                snapshot_at=snapshot_at,
                versions=[self._event_version(version) for version in event_versions],
                observations=self._group_observations(observation_versions),
            )

    def list_event_versions(
        self,
        event_id: int,
        query: EconomicEventVersionsQuery,
    ) -> EconomicEventVersionsResponse:
        """Kunin ang paginated economic event version history."""

        self._validate_id(event_id)

        with self._snapshot() as (
            repository,
            snapshot_at,
        ):
            if repository.get_event(event_id) is None:
                raise EconomicEventNotFoundError("Economic event not found.")

            page = repository.list_event_versions(
                event_id,
                provider_code=query.provider_code,
                limit=query.limit,
                offset=query.offset,
            )

            return EconomicEventVersionsResponse(
                snapshot_at=snapshot_at,
                pagination=self._pagination(
                    page,
                    query,
                ),
                items=[self._event_version(version) for version in page.items],
            )

    def list_observation_versions(
        self,
        observation_id: int,
        query: EconomicPaginationQuery,
    ) -> EconomicObservationVersionsResponse:
        """Kunin ang numerical observation revision history."""

        self._validate_id(observation_id)

        with self._snapshot() as (
            repository,
            snapshot_at,
        ):
            if repository.get_observation(observation_id) is None:
                raise EconomicObservationNotFoundError(
                    "Economic observation not found."
                )

            page = repository.list_observation_versions(
                observation_id,
                limit=query.limit,
                offset=query.offset,
            )

            return EconomicObservationVersionsResponse(
                snapshot_at=snapshot_at,
                pagination=self._pagination(
                    page,
                    query,
                ),
                items=[self._observation_version(version) for version in page.items],
            )

    # ========================================================
    # Economic news
    # ========================================================

    def _news_article(
        self,
        article: EconomicNewsArticle,
    ) -> EconomicNewsArticleResponse:
        """I-convert ang stored official news metadata."""

        return EconomicNewsArticleResponse(
            article_id=article.id,
            article_key=article.article_key,
            headline=article.headline,
            description=article.description,
            category=article.category,
            provenance=self._provenance(
                article,
                provider_code=article.source.code,
            ),
        )

    def list_news(
        self,
        query: EconomicNewsQuery,
    ) -> EconomicNewsResponse:
        """Kunin ang validated economic news page."""

        with self._snapshot() as (
            repository,
            snapshot_at,
        ):
            page = repository.list_news(
                start_date=query.start_date,
                end_date=query.end_date,
                category=query.category,
                provider_code=query.provider_code,
                limit=query.limit,
                offset=query.offset,
            )

            return EconomicNewsResponse(
                snapshot_at=snapshot_at,
                pagination=self._pagination(
                    page,
                    query,
                ),
                items=[self._news_article(article) for article in page.items],
            )

    # ========================================================
    # Provider availability and freshness
    # ========================================================

    @staticmethod
    def _freshness_response(
        capability: EconomicProviderCapability,
        history: EconomicCapabilityHistory | None,
    ) -> EconomicSourceFreshnessResponse:
        """I-convert ang latest provider retrieval history."""

        attempt = history.latest_attempt if history is not None else None

        result = history.latest_result if history is not None else None

        return EconomicSourceFreshnessResponse(
            capability=capability,
            last_attempt_at=(attempt.started_at if attempt is not None else None),
            last_attempt_status=(attempt.status if attempt is not None else None),
            last_attempt_failure_code=(
                attempt.failure_code if attempt is not None else None
            ),
            last_result_at=(result.completed_at if result is not None else None),
            last_result_status=(result.status if result is not None else None),
        )

    def _source_response(
        self,
        *,
        provider_code: str,
        source: EconomicSource | None,
        name: str,
        website_url: str | None,
        repository: EconomicContextQueryRepository,
        configured_codes: frozenset[str],
    ) -> EconomicSourceResponse:
        """Buuin ang provider availability nang walang source mutation."""

        configured = provider_code in configured_codes

        registered = source is not None

        database_active = source.is_active if source is not None else None

        capabilities: set[EconomicProviderCapability] = set()

        if configured:
            provider = self._registry.get(provider_code)

            capabilities.update(provider.capabilities)

        history_by_capability = {}

        if source is not None:
            history = repository.get_source_freshness(source.id)

            history_by_capability = {
                EconomicProviderCapability(item.capability): item for item in history
            }

        # Ibalik din ang historical capabilities ng disabled source.
        freshness_capabilities = capabilities | history_by_capability.keys()

        return EconomicSourceResponse(
            provider_code=provider_code,
            name=name,
            website_url=self._public_url(website_url),
            configured=configured,
            registered=registered,
            database_active=database_active,
            available=(configured and registered and database_active is True),
            capabilities=sorted(
                capabilities,
                key=lambda capability: capability.value,
            ),
            freshness=[
                self._freshness_response(
                    capability,
                    history_by_capability.get(capability),
                )
                for capability in sorted(
                    freshness_capabilities,
                    key=lambda item: item.value,
                )
            ],
        )

    def list_sources(
        self,
    ) -> EconomicSourcesResponse:
        """Kunin ang provider availability at freshness snapshot."""

        configured_codes = frozenset(self._registry.registered_codes())

        official_sources = {
            definition.code: definition for definition in OFFICIAL_ECONOMIC_SOURCES
        }

        with self._snapshot() as (
            repository,
            snapshot_at,
        ):
            registered_sources = {
                source.code: source for source in repository.list_sources()
            }

            all_codes = sorted(
                official_sources.keys() | registered_sources.keys() | configured_codes
            )

            results: list[EconomicSourceResponse] = []

            for provider_code in all_codes:
                source = registered_sources.get(provider_code)

                definition = official_sources.get(provider_code)

                if source is not None:
                    name = source.name
                    website_url = source.website_url

                elif definition is not None:
                    name = definition.name
                    website_url = definition.website_url

                else:
                    # Provider identity lamang kapag walang metadata.
                    name = provider_code

                    website_url = None

                results.append(
                    self._source_response(
                        provider_code=provider_code,
                        source=source,
                        name=name,
                        website_url=website_url,
                        repository=repository,
                        configured_codes=configured_codes,
                    )
                )

            return EconomicSourcesResponse(
                snapshot_at=snapshot_at,
                sources=results,
            )
