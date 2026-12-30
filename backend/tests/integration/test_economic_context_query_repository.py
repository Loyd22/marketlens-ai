"""Integration tests for economic research queries."""

from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.economic_context.contracts import (
    EconomicEventStatus,
    EconomicEventType,
    EconomicNewsCategory,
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
    EconomicObservation,
    EconomicObservationVersion,
    EconomicSource,
)
from app.models.economic_refresh import (
    EconomicImportAttempt,
    EconomicRefreshOperation,
    EconomicRefreshUnit,
)
from app.repositories.economic_context_query_repository import (
    EconomicContextQueryRepository,
)
from app.schemas.economic_context_query import (
    EconomicEventsQuery,
    EconomicEventVersionsQuery,
    EconomicNewsQuery,
    EconomicPaginationQuery,
)
from app.services.economic_context_query_service import (
    EconomicContextQueryService,
    EconomicEventNotFoundError,
    EconomicObservationNotFoundError,
    InvalidStoredEconomicDataError,
)

NOW = datetime(
    2026,
    3,
    10,
    12,
    tzinfo=UTC,
)


@pytest.fixture
def query_context(db_session: Session):
    """Gumawa ng isolated synthetic economic query records."""

    source_a = EconomicSource(
        code="query_provider_a",
        name="Test Provider A",
        is_active=True,
    )

    source_b = EconomicSource(
        code="query_provider_b",
        name="Test Provider B",
        is_active=False,
    )

    operation = EconomicRefreshOperation(
        status="completed",
        requested_start=NOW - timedelta(days=90),
        requested_end=NOW,
        created_at=NOW - timedelta(hours=1),
        started_at=NOW - timedelta(minutes=30),
        completed_at=NOW,
    )

    db_session.add_all([source_a, source_b, operation])

    db_session.flush()

    sources = {
        "a": source_a,
        "b": source_b,
    }

    units = {}

    attempts = {}

    for source_key, source in sources.items():
        for capability in (
            "calendar",
            "observations",
            "news",
        ):
            unit = EconomicRefreshUnit(
                operation_id=operation.id,
                source_id=source.id,
                capability=capability,
                requested_start=NOW - timedelta(days=90),
                requested_end=NOW,
                status="completed",
                max_attempts=3,
            )

            db_session.add(unit)

            db_session.flush()

            attempt = EconomicImportAttempt(
                unit_id=unit.id,
                attempt_number=1,
                execution_token=uuid4(),
                status="completed",
                started_at=NOW - timedelta(minutes=10),
                completed_at=NOW,
            )

            db_session.add(attempt)

            db_session.flush()

            key = (
                source_key,
                capability,
            )

            units[key] = unit

            attempts[key] = attempt

    return {
        "sources": sources,
        "units": units,
        "attempts": attempts,
    }


def add_event(
    session: Session,
    *,
    key: str,
    event_type: str = "fed_rate_decision",
    reference_period: date | None = None,
) -> EconomicEvent:
    """Gumawa ng synthetic economic event identity."""

    event = EconomicEvent(
        event_key=key,
        event_type=event_type,
        country="US",
        reference_period=reference_period,
    )

    session.add(event)

    session.flush()

    return event


def add_event_version(
    session: Session,
    context,
    event: EconomicEvent,
    *,
    version_key: str,
    source_key: str = "a",
    scheduled_at: datetime | None = None,
    scheduled_date: date | None = None,
    released_at: datetime | None = None,
    published_at: datetime | None = None,
    published_date: date | None = None,
    retrieved_at: datetime = NOW,
    status: str = "scheduled",
) -> EconomicEventVersion:
    """Gumawa ng synthetic economic event version."""

    scheduled_precision = "unknown"

    if scheduled_at is not None:
        scheduled_precision = "second"

    elif scheduled_date is not None:
        scheduled_precision = "date_only"

    published_precision = "unknown"
    if published_at is not None:
        published_precision = "second"
    elif published_date is not None:
        published_precision = "date_only"

    version = EconomicEventVersion(
        event_id=event.id,
        source_id=context["sources"][source_key].id,
        import_attempt_id=context["attempts"][
            source_key,
            "calendar",
        ].id,
        version_key=version_key,
        title="Synthetic economic event",
        status=status,
        scheduled_at=scheduled_at,
        scheduled_date=scheduled_date,
        scheduled_precision=scheduled_precision,
        released_at=released_at,
        released_precision=("second" if released_at is not None else "unknown"),
        publisher="Test Publisher",
        source_url="https://example.com/event",
        published_at=published_at,
        published_date=published_date,
        published_precision=published_precision,
        retrieved_at=retrieved_at,
        content_hash="a" * 64,
    )

    session.add(version)

    session.flush()

    return version


def add_observation(
    session: Session,
    context,
    event: EconomicEvent,
    *,
    value_type: str,
    reference_period: date,
) -> EconomicObservation:
    """Gumawa ng synthetic numerical observation identity."""

    observation = EconomicObservation(
        event_id=event.id,
        source_id=context["sources"]["a"].id,
        indicator="cpi_mom",
        value_type=value_type,
        reference_period=reference_period,
    )

    session.add(observation)

    session.flush()

    return observation


def add_observation_version(
    session: Session,
    context,
    observation: EconomicObservation,
    *,
    version_key: str,
    value: str,
    retrieved_at: datetime = NOW,
) -> EconomicObservationVersion:
    """Gumawa ng synthetic numerical observation version."""

    version = EconomicObservationVersion(
        observation_id=observation.id,
        import_attempt_id=context["attempts"][
            "a",
            "observations",
        ].id,
        version_key=version_key,
        value=Decimal(value),
        publisher="Test Publisher",
        source_url="https://example.com/observation",
        retrieved_at=retrieved_at,
        content_hash="b" * 64,
    )

    session.add(version)

    session.flush()

    return version


def add_news(
    session: Session,
    context,
    *,
    article_key: str,
    published_at: datetime | None = None,
    published_date: date | None = None,
    category: str = "monetary_policy",
    source_key: str = "a",
) -> EconomicNewsArticle:
    """Gumawa ng synthetic economic news metadata."""

    precision = "unknown"

    if published_at is not None:
        precision = "second"

    elif published_date is not None:
        precision = "date_only"

    article = EconomicNewsArticle(
        source_id=context["sources"][source_key].id,
        import_attempt_id=context["attempts"][
            source_key,
            "news",
        ].id,
        article_key=article_key,
        headline="Synthetic economic news",
        category=category,
        source_url=f"https://example.com/{article_key}",
        publisher="Test Publisher",
        published_at=published_at,
        published_date=published_date,
        published_precision=precision,
        retrieved_at=NOW,
        content_hash="c" * 64,
    )

    session.add(article)

    session.flush()

    return article


def test_latest_event_selected_before_date_filter(
    db_session,
    query_context,
) -> None:
    """Hindi dapat lumabas ang outdated scheduled version."""

    event = add_event(
        db_session,
        key="query-rescheduled-event",
    )

    add_event_version(
        db_session,
        query_context,
        event,
        version_key="v1",
        scheduled_date=date(2026, 1, 15),
        retrieved_at=NOW - timedelta(days=2),
    )

    latest = add_event_version(
        db_session,
        query_context,
        event,
        version_key="v2",
        scheduled_date=date(2026, 2, 12),
    )

    repository = EconomicContextQueryRepository(db_session)

    january = repository.list_events(
        start_date=date(2026, 1, 1),
        end_date=date(2026, 2, 1),
        provider_code="query_provider_a",
    )

    february = repository.list_events(
        start_date=date(2026, 2, 1),
        end_date=date(2026, 3, 1),
        provider_code="query_provider_a",
    )

    assert january.items == ()

    assert [item.id for item in february.items] == [latest.id]


def test_latest_event_versions_preserve_sources(
    db_session,
    query_context,
) -> None:
    """Panatilihin ang hiwalay na versions ng bawat provider."""

    event = add_event(
        db_session,
        key="query-multiple-sources",
    )

    add_event_version(
        db_session,
        query_context,
        event,
        version_key="a-v1",
        scheduled_date=date(2026, 2, 10),
        retrieved_at=NOW - timedelta(days=1),
    )

    latest_a = add_event_version(
        db_session,
        query_context,
        event,
        version_key="a-v2",
        scheduled_date=date(2026, 2, 11),
    )

    latest_b = add_event_version(
        db_session,
        query_context,
        event,
        version_key="b-v1",
        source_key="b",
        scheduled_date=date(2026, 2, 12),
    )

    repository = EconomicContextQueryRepository(db_session)

    versions = repository.list_latest_event_versions(event.id)

    assert {version.id for version in versions} == {
        latest_a.id,
        latest_b.id,
    }

    # Readable pa rin ang historical records ng inactive source.
    assert latest_b.source.is_active is False

    history = repository.list_event_versions(event.id)

    assert len(history.items) == 3


def test_event_status_and_type_filters(
    db_session,
    query_context,
) -> None:
    """Gamitin ang latest status sa economic event filtering."""

    event = add_event(
        db_session,
        key="query-status-event",
    )

    add_event_version(
        db_session,
        query_context,
        event,
        version_key="scheduled",
        scheduled_date=date(2026, 3, 8),
        retrieved_at=NOW - timedelta(days=1),
    )

    released = add_event_version(
        db_session,
        query_context,
        event,
        version_key="released",
        scheduled_date=date(2026, 3, 8),
        status="released",
    )

    repository = EconomicContextQueryRepository(db_session)

    scheduled = repository.list_events(
        start_date=date(2026, 3, 1),
        end_date=date(2026, 3, 10),
        status=EconomicEventStatus.SCHEDULED,
        provider_code="query_provider_a",
    )

    results = repository.list_events(
        start_date=date(2026, 3, 1),
        end_date=date(2026, 3, 10),
        status=EconomicEventStatus.RELEASED,
        event_type=EconomicEventType.FED_RATE_DECISION,
        provider_code="query_provider_a",
    )

    assert scheduled.items == ()

    assert [version.id for version in results.items] == [released.id]


def test_calendar_precision_and_exclusive_boundary(
    db_session,
    query_context,
) -> None:
    """Tamang isama ang date-only at Eastern calendar boundaries."""

    exact_event = add_event(
        db_session,
        key="query-exact-time",
    )

    exact = add_event_version(
        db_session,
        query_context,
        exact_event,
        version_key="v1",
        scheduled_at=datetime(2026, 3, 9, 3, 59, tzinfo=UTC),
    )

    date_only_event = add_event(
        db_session,
        key="query-date-only",
    )

    date_only = add_event_version(
        db_session,
        query_context,
        date_only_event,
        version_key="v1",
        scheduled_date=date(2026, 3, 8),
    )

    excluded_event = add_event(
        db_session,
        key="query-outside-boundary",
    )

    add_event_version(
        db_session,
        query_context,
        excluded_event,
        version_key="v1",
        scheduled_at=datetime(2026, 3, 9, 4, tzinfo=UTC),
    )

    unknown_event = add_event(
        db_session,
        key="query-unknown-time",
    )

    add_event_version(
        db_session,
        query_context,
        unknown_event,
        version_key="v1",
    )

    repository = EconomicContextQueryRepository(db_session)

    result = repository.list_events(
        start_date=date(2026, 3, 8),
        end_date=date(2026, 3, 9),
        provider_code="query_provider_a",
    )

    assert {version.id for version in result.items} == {
        exact.id,
        date_only.id,
    }

    assert date_only.scheduled_at is None


def test_release_date_used_when_schedule_unknown(
    db_session,
    query_context,
) -> None:
    """Gamitin ang official release kapag walang schedule."""

    event = add_event(
        db_session,
        key="query-release-fallback",
    )

    version = add_event_version(
        db_session,
        query_context,
        event,
        version_key="v1",
        released_at=datetime(2026, 3, 8, 12, tzinfo=UTC),
        status="released",
    )

    repository = EconomicContextQueryRepository(db_session)

    result = repository.list_events(
        start_date=date(2026, 3, 8),
        end_date=date(2026, 3, 9),
        provider_code="query_provider_a",
    )

    assert [item.id for item in result.items] == [version.id]


@pytest.mark.parametrize(
    ("published_at", "published_date"),
    [
        (datetime(2026, 3, 9, 3, 59, tzinfo=UTC), None),
        (None, date(2026, 3, 8)),
    ],
)
def test_released_event_visible_using_publication_date(
    db_session,
    query_context,
    published_at,
    published_date,
) -> None:
    """Nasasama ang latest released event gamit ang publication evidence."""
    event = add_event(db_session, key="query-publication-fallback")
    add_event_version(
        db_session,
        query_context,
        event,
        version_key="scheduled",
        scheduled_date=date(2026, 3, 8),
        retrieved_at=NOW - timedelta(days=1),
    )
    released = add_event_version(
        db_session,
        query_context,
        event,
        version_key="released",
        status="released",
        published_at=published_at,
        published_date=published_date,
    )
    scheduled = add_event(db_session, key="query-unconfirmed-publication")
    add_event_version(
        db_session,
        query_context,
        scheduled,
        version_key="unknown-schedule",
        published_at=published_at,
        published_date=published_date,
    )

    repository = EconomicContextQueryRepository(db_session)
    result = repository.list_events(
        start_date=date(2026, 3, 8),
        end_date=date(2026, 3, 9),
        provider_code="query_provider_a",
    )
    next_day = repository.list_events(
        start_date=date(2026, 3, 9),
        end_date=date(2026, 3, 10),
        provider_code="query_provider_a",
    )

    assert [item.id for item in result.items] == [released.id]
    assert next_day.items == ()
    assert released.scheduled_precision == "unknown"
    assert released.released_precision == "unknown"
    assert released.published_at == published_at
    assert released.published_date == published_date


def test_known_event_dates_take_precedence_over_publication(
    db_session,
    query_context,
) -> None:
    """Hindi pinapalitan ng publication date ang known schedule o release."""
    scheduled = add_event(db_session, key="query-known-schedule")
    add_event_version(
        db_session,
        query_context,
        scheduled,
        version_key="scheduled",
        scheduled_date=date(2026, 3, 7),
        status="released",
        published_date=date(2026, 3, 8),
    )
    released = add_event(db_session, key="query-known-release")
    add_event_version(
        db_session,
        query_context,
        released,
        version_key="released",
        released_at=datetime(2026, 3, 7, 12, tzinfo=UTC),
        status="released",
        published_date=date(2026, 3, 8),
    )
    repository = EconomicContextQueryRepository(db_session)
    result = repository.list_events(
        start_date=date(2026, 3, 8),
        end_date=date(2026, 3, 9),
        provider_code="query_provider_a",
    )
    assert result.items == ()


def test_event_pagination(
    db_session,
    query_context,
) -> None:
    """May deterministic ordering at bounded page results."""

    expected_ids = []

    for day in (1, 2, 3):
        event = add_event(
            db_session,
            key=f"query-pagination-{day}",
        )

        version = add_event_version(
            db_session,
            query_context,
            event,
            version_key="v1",
            scheduled_date=date(2026, 3, day),
        )

        expected_ids.append(version.id)

    repository = EconomicContextQueryRepository(db_session)

    first = repository.list_events(
        start_date=date(2026, 3, 1),
        end_date=date(2026, 3, 4),
        provider_code="query_provider_a",
        limit=2,
    )

    second = repository.list_events(
        start_date=date(2026, 3, 1),
        end_date=date(2026, 3, 4),
        provider_code="query_provider_a",
        limit=2,
        offset=2,
    )

    assert [version.id for version in first.items] == expected_ids[:2]

    assert first.has_more is True

    assert [version.id for version in second.items] == expected_ids[2:]

    assert second.has_more is False


def test_latest_observations_preserve_reference_periods(
    db_session,
    query_context,
) -> None:
    """Panatilihin ang revised values at previous reference period."""

    event = add_event(
        db_session,
        key="query-cpi-release",
        event_type="cpi_release",
        reference_period=date(2026, 2, 1),
    )

    actual = add_observation(
        db_session,
        query_context,
        event,
        value_type="actual",
        reference_period=date(2026, 2, 1),
    )

    previous = add_observation(
        db_session,
        query_context,
        event,
        value_type="previous",
        reference_period=date(2026, 1, 1),
    )

    add_observation_version(
        db_session,
        query_context,
        actual,
        version_key="actual-v1",
        value="0.30",
        retrieved_at=NOW - timedelta(days=1),
    )

    latest_actual = add_observation_version(
        db_session,
        query_context,
        actual,
        version_key="actual-v2",
        value="0.40",
    )

    previous_version = add_observation_version(
        db_session,
        query_context,
        previous,
        version_key="previous-v1",
        value="0.20",
    )

    repository = EconomicContextQueryRepository(db_session)

    results = repository.list_latest_observation_versions(event.id)

    assert {version.id for version in results} == {
        latest_actual.id,
        previous_version.id,
    }

    assert latest_actual.value == Decimal("0.40")

    assert previous_version.observation.reference_period == date(2026, 1, 1)

    history = repository.list_observation_versions(actual.id)

    assert len(history.items) == 2

    assert history.items[0].id == latest_actual.id


def test_news_date_only_and_category_filter(
    db_session,
    query_context,
) -> None:
    """I-filter ang news gamit ang tunay na publication precision."""

    exact = add_news(
        db_session,
        query_context,
        article_key="exact-news",
        published_at=datetime(2026, 3, 9, 3, 59, tzinfo=UTC),
    )

    date_only = add_news(
        db_session,
        query_context,
        article_key="date-only-news",
        published_date=date(2026, 3, 8),
    )

    add_news(
        db_session,
        query_context,
        article_key="outside-news",
        published_at=datetime(2026, 3, 9, 4, tzinfo=UTC),
    )

    add_news(
        db_session,
        query_context,
        article_key="unknown-news",
    )

    add_news(
        db_session,
        query_context,
        article_key="employment-news",
        published_date=date(2026, 3, 8),
        category="employment",
    )

    repository = EconomicContextQueryRepository(db_session)

    result = repository.list_news(
        start_date=date(2026, 3, 8),
        end_date=date(2026, 3, 9),
        category=EconomicNewsCategory.MONETARY_POLICY,
        provider_code="query_provider_a",
    )

    assert [article.id for article in result.items] == [
        exact.id,
        date_only.id,
    ]

    assert date_only.published_at is None


def test_source_freshness_preserves_previous_result(
    db_session,
    query_context,
) -> None:
    """Hindi nawawala ang previous result matapos ang failed request."""

    unit = query_context["units"][
        "a",
        "news",
    ]

    previous_result = query_context["attempts"][
        "a",
        "news",
    ]

    failed_attempt = EconomicImportAttempt(
        unit_id=unit.id,
        attempt_number=2,
        execution_token=uuid4(),
        status="failed",
        started_at=NOW + timedelta(minutes=1),
        completed_at=NOW + timedelta(minutes=2),
        failure_code="provider_error",
    )

    db_session.add(failed_attempt)

    db_session.flush()

    repository = EconomicContextQueryRepository(db_session)

    history = repository.get_source_freshness(query_context["sources"]["a"].id)

    news_history = next(item for item in history if item.capability == "news")

    assert news_history.latest_attempt.id == failed_attempt.id

    assert news_history.latest_result.id == previous_result.id


def test_invalid_repository_pagination(
    db_session,
) -> None:
    """May bounded pagination kahit direct repository access."""

    repository = EconomicContextQueryRepository(db_session)

    with pytest.raises(InvalidEconomicContractError):
        repository.list_events(
            start_date=date(2026, 3, 1),
            end_date=date(2026, 3, 10),
            limit=101,
        )


def test_missing_economic_identity(
    db_session,
) -> None:
    """Normal ang None kapag walang existing identity."""

    repository = EconomicContextQueryRepository(db_session)

    assert repository.get_event(-1) is None

    assert repository.get_observation(-1) is None


@pytest.fixture
def query_service(
    db_session,
    monkeypatch,
):
    """Ihanda ang query service gamit ang rollback-only fixture."""

    @contextmanager
    def test_snapshot(_factory):
        """Gamitin ang isolated test session para sa mapping tests."""

        yield db_session

    monkeypatch.setattr(
        "app.services.economic_context_query_service.read_only_snapshot",
        test_snapshot,
    )

    factory = sessionmaker(
        bind=db_session.get_bind(),
        autoflush=False,
        expire_on_commit=False,
    )

    provider = Mock()

    provider.code = "query_provider_a"

    provider.capabilities = frozenset(
        {
            EconomicProviderCapability.CALENDAR,
            EconomicProviderCapability.OBSERVATIONS,
            EconomicProviderCapability.NEWS,
        }
    )

    registry = EconomicProviderRegistry([provider])

    service = EconomicContextQueryService(
        factory,
        registry,
    )

    return service, provider


def test_query_service_event_detail(
    db_session,
    query_context,
    query_service,
) -> None:
    """I-map ang event versions at exact observation reference periods."""

    service, provider = query_service

    event = add_event(
        db_session,
        key="service-cpi-event",
        event_type="cpi_release",
        reference_period=date(2026, 2, 1),
    )

    event_version = add_event_version(
        db_session,
        query_context,
        event,
        version_key="v1",
        scheduled_date=date(2026, 3, 8),
    )

    actual = add_observation(
        db_session,
        query_context,
        event,
        value_type="actual",
        reference_period=date(2026, 2, 1),
    )

    previous = add_observation(
        db_session,
        query_context,
        event,
        value_type="previous",
        reference_period=date(2026, 1, 1),
    )

    add_observation_version(
        db_session,
        query_context,
        actual,
        version_key="actual-v1",
        value="0.30",
        retrieved_at=NOW - timedelta(days=1),
    )

    add_observation_version(
        db_session,
        query_context,
        actual,
        version_key="actual-v2",
        value="0.40",
    )

    add_observation_version(
        db_session,
        query_context,
        previous,
        version_key="previous-v1",
        value="0.20",
    )

    result = service.get_event_detail(event.id)

    assert result.event_id == event.id

    assert len(result.versions) == 1

    assert result.versions[0].version_id == event_version.id

    assert result.versions[0].scheduled.precision == "date_only"

    assert result.versions[0].scheduled.at is None

    groups = {group.reference_period: group for group in result.observations}

    february = groups[date(2026, 2, 1)]

    january = groups[date(2026, 1, 1)]

    assert february.actual is not None

    assert february.actual.value == Decimal("0.40")

    assert february.forecast is None

    assert february.previous is None

    assert january.previous is not None

    assert january.previous.value == Decimal("0.20")

    assert january.actual is None

    history = service.list_observation_versions(
        actual.id,
        EconomicPaginationQuery(),
    )

    assert len(history.items) == 2

    assert history.items[0].value == Decimal("0.40")

    provider.fetch.assert_not_called()


def test_query_service_event_pagination(
    db_session,
    query_context,
    query_service,
) -> None:
    """Ibalik ang validated calendar pagination at provenance."""

    service, _ = query_service

    for day in (1, 2):
        event = add_event(
            db_session,
            key=f"service-page-{day}",
        )

        add_event_version(
            db_session,
            query_context,
            event,
            version_key="v1",
            scheduled_date=date(2026, 3, day),
        )

    result = service.list_events(
        EconomicEventsQuery(
            start_date="2026-03-01",
            end_date="2026-03-03",
            provider_code="query_provider_a",
            limit=1,
        )
    )

    assert len(result.items) == 1

    assert result.pagination.has_more is True

    payload = result.model_dump(mode="json")

    assert payload["items"][0]["provenance"]["provider_code"] == "query_provider_a"

    assert payload["items"][0]["scheduled"]["at"] is None


def test_query_service_news_from_inactive_source(
    db_session,
    query_context,
    query_service,
) -> None:
    """Readable pa rin ang evidence ng inactive provider."""

    service, provider = query_service

    article = add_news(
        db_session,
        query_context,
        article_key="service-inactive-news",
        published_date=date(2026, 3, 8),
        source_key="b",
    )

    response = service.list_news(
        EconomicNewsQuery(
            start_date="2026-03-08",
            end_date="2026-03-09",
            provider_code="query_provider_b",
        )
    )

    assert len(response.items) == 1

    assert response.items[0].article_id == article.id

    assert response.items[0].provenance.published.date == date(2026, 3, 8)

    assert response.items[0].provenance.published.at is None

    provider.fetch.assert_not_called()


def test_query_service_source_availability(
    query_context,
    query_service,
) -> None:
    """Ihiwalay ang configuration at database activation."""

    service, provider = query_service

    response = service.list_sources()

    sources = {source.provider_code: source for source in response.sources}

    assert sources["query_provider_a"].available is True

    assert sources["query_provider_b"].available is False

    assert sources["query_provider_b"].registered is True

    assert sources["query_provider_b"].configured is False

    assert len(sources["query_provider_b"].freshness) == 3

    # Kilala ang official sources kahit hindi pa registered.
    assert sources["bls"].available is False

    assert sources["federal_reserve"].available is False

    provider.fetch.assert_not_called()


def test_query_service_missing_event(
    query_service,
) -> None:
    """Mag-report ng missing event gamit ang service exception."""

    service, _ = query_service

    with pytest.raises(EconomicEventNotFoundError):
        service.get_event_detail(9_223_372_036_854_775_807)

    with pytest.raises(EconomicEventNotFoundError):
        service.list_event_versions(
            9_223_372_036_854_775_807,
            EconomicEventVersionsQuery(),
        )


def test_query_service_missing_observation(
    query_service,
) -> None:
    """Mag-report ng missing observation identity."""

    service, _ = query_service

    with pytest.raises(EconomicObservationNotFoundError):
        service.list_observation_versions(
            9_223_372_036_854_775_807,
            EconomicPaginationQuery(),
        )


def test_query_service_rejects_unsafe_source_url(
    db_session,
    query_context,
    query_service,
) -> None:
    """Huwag ibalik ang unsafe stored URL sa response."""

    service, _ = query_service

    event = add_event(
        db_session,
        key="service-invalid-url",
    )

    version = add_event_version(
        db_session,
        query_context,
        event,
        version_key="v1",
        scheduled_date=date(2026, 3, 8),
    )

    # Synthetic invalid in-memory value para sa mapping safety test.
    version.source_url = "javascript:alert(1)"

    with pytest.raises(InvalidStoredEconomicDataError):
        service._event_version(version)
