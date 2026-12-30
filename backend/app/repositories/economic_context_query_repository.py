"""Read-only queries for economic research evidence."""

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Generic, TypeVar

from sqlalchemy import Date, Select, case, cast, func, select
from sqlalchemy.orm import Session, contains_eager

from app.economic_context.contracts import (
    EconomicEventStatus,
    EconomicEventType,
    EconomicNewsCategory,
)
from app.economic_context.exceptions import (
    InvalidEconomicContractError,
)
from app.economic_context.provider_contracts import (
    validate_provider_code,
)
from app.models.economic_context import (
    EconomicEvent,
    EconomicEventVersion,
    EconomicNewsArticle,
    EconomicObservation,
    EconomicObservationVersion,
    EconomicSource,
)
from app.models.economic_refresh import (
    EconomicImportAttempt,
    EconomicRefreshUnit,
)

DEFAULT_PAGE_SIZE = 50

MAX_PAGE_SIZE = 100

MAX_PAGE_OFFSET = 10_000

MAX_QUERY_DAYS = 366

CALENDAR_TIMEZONE = "America/New_York"


T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class EconomicQueryPage(Generic[T]):
    """Naglalaman ng bounded query results."""

    items: tuple[T, ...]

    has_more: bool


@dataclass(frozen=True, slots=True)
class EconomicCapabilityHistory:
    """Naglalaman ng latest retrieval history ng capability."""

    capability: str

    latest_attempt: EconomicImportAttempt | None

    latest_result: EconomicImportAttempt | None


class EconomicContextQueryRepository:
    """Namamahala sa read-only economic research queries."""

    def __init__(self, session: Session) -> None:
        """Tanggapin ang database session mula sa caller."""

        self._session = session

    # ========================================================
    # Shared query helpers
    # ========================================================

    @staticmethod
    def _validate_date_range(
        start_date: date,
        end_date: date,
    ) -> None:
        """Tiyaking valid at bounded ang calendar interval."""

        if type(start_date) is not date or type(end_date) is not date:
            raise InvalidEconomicContractError(
                "Economic query requires calendar dates."
            )

        if start_date >= end_date:
            raise InvalidEconomicContractError("Calendar start must be before end.")

        if (end_date - start_date).days > MAX_QUERY_DAYS:
            raise InvalidEconomicContractError("Economic query cannot exceed 366 days.")

    @staticmethod
    def _validate_pagination(
        limit: int,
        offset: int,
    ) -> None:
        """Limitahan ang dami ng query results."""

        if type(limit) is not int or not 1 <= limit <= MAX_PAGE_SIZE:
            raise InvalidEconomicContractError(
                "Economic query limit must be between 1 and 100."
            )

        if type(offset) is not int or not 0 <= offset <= MAX_PAGE_OFFSET:
            raise InvalidEconomicContractError("Economic query offset is invalid.")

    def _paginate(
        self,
        statement: Select[tuple[T]],
        *,
        limit: int,
        offset: int,
    ) -> EconomicQueryPage[T]:
        """Kumuha ng page at alamin kung may kasunod pa."""

        self._validate_pagination(
            limit,
            offset,
        )

        # Isang extra record para malaman kung may next page.
        rows = list(
            self._session.scalars(statement.offset(offset).limit(limit + 1)).all()
        )

        return EconomicQueryPage(
            items=tuple(rows[:limit]),
            has_more=len(rows) > limit,
        )

    def get_snapshot_at(self) -> datetime:
        """Kunin ang database transaction reference time."""

        value = self._session.scalar(select(func.transaction_timestamp()))

        if not isinstance(value, datetime):
            raise RuntimeError("Economic query snapshot time is unavailable.")

        return value.astimezone(UTC)

    @staticmethod
    def _calendar_date(
        timestamp_column,
        date_column,
    ):
        """Kunin ang US Eastern calendar date nang walang fake time."""

        return func.coalesce(
            date_column,
            cast(
                func.timezone(
                    CALENDAR_TIMEZONE,
                    timestamp_column,
                ),
                Date,
            ),
        )

    # ========================================================
    # Economic sources
    # ========================================================

    def list_sources(self) -> tuple[EconomicSource, ...]:
        """Kunin ang registered sources kasama ang inactive."""

        statement = select(EconomicSource).order_by(EconomicSource.code.asc())

        return tuple(self._session.scalars(statement).all())

    # ========================================================
    # Economic events
    # ========================================================

    def get_event(
        self,
        event_id: int,
    ) -> EconomicEvent | None:
        """Hanapin ang stable economic event identity."""

        return self._session.get(
            EconomicEvent,
            event_id,
        )

    @staticmethod
    def _event_version_statement():
        """Ihanda ang event version query kasama ang parent data."""

        return (
            select(EconomicEventVersion)
            .join(EconomicEventVersion.event)
            .join(EconomicEventVersion.source)
            .options(
                contains_eager(EconomicEventVersion.event),
                contains_eager(EconomicEventVersion.source),
            )
        )

    def _latest_event_statement(
        self,
        *,
        event_id: int | None = None,
    ):
        """Piliin ang latest retrieved version bawat event at source."""

        ranked = select(
            EconomicEventVersion.id.label("version_id"),
            func.row_number()
            .over(
                partition_by=(
                    EconomicEventVersion.event_id,
                    EconomicEventVersion.source_id,
                ),
                order_by=(
                    EconomicEventVersion.retrieved_at.desc(),
                    EconomicEventVersion.id.desc(),
                ),
            )
            .label("version_rank"),
        )

        if event_id is not None:
            ranked = ranked.where(EconomicEventVersion.event_id == event_id)

        ranked_versions = ranked.subquery()

        return (
            self._event_version_statement()
            .join(
                ranked_versions,
                EconomicEventVersion.id == ranked_versions.c.version_id,
            )
            .where(ranked_versions.c.version_rank == 1)
        )

    def list_events(
        self,
        *,
        start_date: date,
        end_date: date,
        event_type: EconomicEventType | None = None,
        status: EconomicEventStatus | None = None,
        provider_code: str | None = None,
        limit: int = DEFAULT_PAGE_SIZE,
        offset: int = 0,
    ) -> EconomicQueryPage[EconomicEventVersion]:
        """Kunin ang latest economic events sa requested period."""

        self._validate_date_range(
            start_date,
            end_date,
        )

        # Piliin muna ang latest version bago mag-filter.
        statement = self._latest_event_statement()

        # Unahin ang schedule, saka ang release. Para sa released event na
        # parehong unknown, gamitin ang publication evidence sa date filter.
        # Hindi binabago ang stored scheduled o released timestamp.
        event_timestamp = case(
            (
                EconomicEventVersion.scheduled_precision != "unknown",
                EconomicEventVersion.scheduled_at,
            ),
            (
                EconomicEventVersion.released_precision != "unknown",
                EconomicEventVersion.released_at,
            ),
            (
                EconomicEventVersion.status == EconomicEventStatus.RELEASED.value,
                EconomicEventVersion.published_at,
            ),
        )

        event_date = case(
            (
                EconomicEventVersion.scheduled_precision != "unknown",
                EconomicEventVersion.scheduled_date,
            ),
            (
                EconomicEventVersion.released_precision != "unknown",
                EconomicEventVersion.released_date,
            ),
            (
                EconomicEventVersion.status == EconomicEventStatus.RELEASED.value,
                EconomicEventVersion.published_date,
            ),
        )

        calendar_day = self._calendar_date(
            event_timestamp,
            event_date,
        )

        statement = statement.where(
            calendar_day >= start_date,
            calendar_day < end_date,
        )

        if event_type is not None:
            statement = statement.where(EconomicEvent.event_type == event_type.value)

        if status is not None:
            statement = statement.where(EconomicEventVersion.status == status.value)

        if provider_code is not None:
            validate_provider_code(provider_code)

            statement = statement.where(EconomicSource.code == provider_code)

        # Date-only records ay hindi binibigyan ng imbentong oras.
        statement = statement.order_by(
            calendar_day.asc(),
            event_timestamp.asc().nulls_last(),
            EconomicSource.code.asc(),
            EconomicEventVersion.id.asc(),
        )

        return self._paginate(
            statement,
            limit=limit,
            offset=offset,
        )

    def list_latest_event_versions(
        self,
        event_id: int,
        *,
        provider_code: str | None = None,
    ) -> tuple[EconomicEventVersion, ...]:
        """Kunin ang latest version ng event mula sa bawat source."""

        statement = self._latest_event_statement(
            event_id=event_id,
        )

        if provider_code is not None:
            validate_provider_code(provider_code)

            statement = statement.where(EconomicSource.code == provider_code)

        statement = statement.order_by(
            EconomicSource.code.asc(),
            EconomicEventVersion.id.desc(),
        )

        return tuple(self._session.scalars(statement).all())

    def list_event_versions(
        self,
        event_id: int,
        *,
        provider_code: str | None = None,
        limit: int = DEFAULT_PAGE_SIZE,
        offset: int = 0,
    ) -> EconomicQueryPage[EconomicEventVersion]:
        """Kunin ang preserved event version history."""

        statement = self._event_version_statement().where(
            EconomicEventVersion.event_id == event_id
        )

        if provider_code is not None:
            validate_provider_code(provider_code)

            statement = statement.where(EconomicSource.code == provider_code)

        statement = statement.order_by(
            EconomicEventVersion.retrieved_at.desc(),
            EconomicEventVersion.id.desc(),
        )

        return self._paginate(
            statement,
            limit=limit,
            offset=offset,
        )

    # ========================================================
    # Economic observations
    # ========================================================

    def get_observation(
        self,
        observation_id: int,
    ) -> EconomicObservation | None:
        """Hanapin ang stable numerical observation identity."""

        return self._session.get(
            EconomicObservation,
            observation_id,
        )

    @staticmethod
    def _observation_version_statement():
        """Ihanda ang observation query kasama ang source identity."""

        return (
            select(EconomicObservationVersion)
            .join(EconomicObservationVersion.observation)
            .join(EconomicObservation.source)
            .options(
                contains_eager(EconomicObservationVersion.observation).contains_eager(
                    EconomicObservation.source
                )
            )
        )

    def list_latest_observation_versions(
        self,
        event_id: int,
        *,
        provider_code: str | None = None,
    ) -> tuple[EconomicObservationVersion, ...]:
        """Kunin ang latest version ng bawat observation identity."""

        ranked = (
            select(
                EconomicObservationVersion.id.label("version_id"),
                func.row_number()
                .over(
                    partition_by=(EconomicObservationVersion.observation_id),
                    order_by=(
                        EconomicObservationVersion.retrieved_at.desc(),
                        EconomicObservationVersion.id.desc(),
                    ),
                )
                .label("version_rank"),
            )
            .join(EconomicObservationVersion.observation)
            .where(EconomicObservation.event_id == event_id)
            .subquery()
        )

        statement = (
            self._observation_version_statement()
            .join(
                ranked,
                EconomicObservationVersion.id == ranked.c.version_id,
            )
            .where(ranked.c.version_rank == 1)
        )

        if provider_code is not None:
            validate_provider_code(provider_code)

            statement = statement.where(EconomicSource.code == provider_code)

        statement = statement.order_by(
            EconomicSource.code.asc(),
            EconomicObservation.indicator.asc(),
            EconomicObservation.reference_period.asc().nulls_last(),
            EconomicObservation.value_type.asc(),
            EconomicObservationVersion.id.asc(),
        )

        return tuple(self._session.scalars(statement).all())

    def list_observation_versions(
        self,
        observation_id: int,
        *,
        limit: int = DEFAULT_PAGE_SIZE,
        offset: int = 0,
    ) -> EconomicQueryPage[EconomicObservationVersion]:
        """Kunin ang numerical observation revision history."""

        statement = (
            self._observation_version_statement()
            .where(EconomicObservationVersion.observation_id == observation_id)
            .order_by(
                EconomicObservationVersion.retrieved_at.desc(),
                EconomicObservationVersion.id.desc(),
            )
        )

        return self._paginate(
            statement,
            limit=limit,
            offset=offset,
        )

    # ========================================================
    # Economic news
    # ========================================================

    def list_news(
        self,
        *,
        start_date: date,
        end_date: date,
        category: EconomicNewsCategory | None = None,
        provider_code: str | None = None,
        limit: int = DEFAULT_PAGE_SIZE,
        offset: int = 0,
    ) -> EconomicQueryPage[EconomicNewsArticle]:
        """Kunin ang stored economic news ayon sa publication date."""

        self._validate_date_range(
            start_date,
            end_date,
        )

        publication_day = self._calendar_date(
            EconomicNewsArticle.published_at,
            EconomicNewsArticle.published_date,
        )

        statement = (
            select(EconomicNewsArticle)
            .join(EconomicNewsArticle.source)
            .options(contains_eager(EconomicNewsArticle.source))
            .where(
                publication_day >= start_date,
                publication_day < end_date,
            )
        )

        if category is not None:
            statement = statement.where(EconomicNewsArticle.category == category.value)

        if provider_code is not None:
            validate_provider_code(provider_code)

            statement = statement.where(EconomicSource.code == provider_code)

        statement = statement.order_by(
            publication_day.desc(),
            EconomicNewsArticle.published_at.desc().nulls_last(),
            EconomicNewsArticle.id.desc(),
        )

        return self._paginate(
            statement,
            limit=limit,
            offset=offset,
        )

    # ========================================================
    # Provider retrieval history
    # ========================================================

    def _latest_attempts_by_capability(
        self,
        source_id: int,
        *,
        results_only: bool,
    ) -> dict[str, EconomicImportAttempt]:
        """Kunin ang latest attempt o usable retrieval result."""

        if results_only:
            ordering = (
                EconomicImportAttempt.completed_at.desc(),
                EconomicImportAttempt.id.desc(),
            )

        else:
            ordering = (
                EconomicImportAttempt.started_at.desc(),
                EconomicImportAttempt.id.desc(),
            )

        ranked = (
            select(
                EconomicRefreshUnit.capability.label("capability"),
                EconomicImportAttempt.id.label("attempt_id"),
                func.row_number()
                .over(
                    partition_by=(EconomicRefreshUnit.capability),
                    order_by=ordering,
                )
                .label("attempt_rank"),
            )
            .select_from(EconomicRefreshUnit)
            .join(
                EconomicImportAttempt,
                EconomicImportAttempt.unit_id == EconomicRefreshUnit.id,
            )
            .where(EconomicRefreshUnit.source_id == source_id)
        )

        if results_only:
            ranked = ranked.where(
                EconomicImportAttempt.status.in_(("completed", "partial"))
            )

        ranked_attempts = ranked.subquery()

        statement = (
            select(
                ranked_attempts.c.capability,
                EconomicImportAttempt,
            )
            .select_from(ranked_attempts)
            .join(
                EconomicImportAttempt,
                EconomicImportAttempt.id == ranked_attempts.c.attempt_id,
            )
            .where(ranked_attempts.c.attempt_rank == 1)
        )

        return {
            capability: attempt
            for capability, attempt in self._session.execute(statement).all()
        }

    def get_source_freshness(
        self,
        source_id: int,
    ) -> tuple[EconomicCapabilityHistory, ...]:
        """Kunin ang latest retrieval history ng provider."""

        latest_attempts = self._latest_attempts_by_capability(
            source_id,
            results_only=False,
        )

        latest_results = self._latest_attempts_by_capability(
            source_id,
            results_only=True,
        )

        capabilities = sorted(latest_attempts.keys() | latest_results.keys())

        return tuple(
            EconomicCapabilityHistory(
                capability=capability,
                latest_attempt=latest_attempts.get(capability),
                latest_result=latest_results.get(capability),
            )
            for capability in capabilities
        )
