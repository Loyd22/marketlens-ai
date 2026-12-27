"""Integration tests for the economic news repository."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.economic_context.contracts import (
    EconomicNewsArticle as EconomicNewsArticleContract,
)
from app.economic_context.contracts import (
    EconomicNewsCategory,
    EconomicProvenance,
    EconomicTimestamp,
    TimestampPrecision,
)
from app.economic_context.exceptions import (
    EconomicDataConflictError,
    InvalidEconomicContractError,
)
from app.models.economic_context import EconomicSource
from app.models.economic_refresh import (
    EconomicImportAttempt,
    EconomicRefreshOperation,
    EconomicRefreshUnit,
)
from app.repositories.economic_news_repository import (
    EconomicNewsRepository,
)

NOW = datetime(2026, 2, 11, 14, 0, tzinfo=UTC)


@pytest.fixture
def news_context(db_session: Session):
    """Gumawa ng test source at news import attempt."""

    source = EconomicSource(
        code="test_news_provider",
        name="Test News Provider",
        is_active=True,
    )

    operation = EconomicRefreshOperation(
        status="running",
        requested_start=NOW - timedelta(days=7),
        requested_end=NOW,
        worker_id="test-news-worker",
        lease_token=uuid4(),
        lease_expires_at=NOW + timedelta(minutes=10),
        started_at=NOW,
    )

    db_session.add_all([source, operation])
    db_session.flush()

    unit = EconomicRefreshUnit(
        operation_id=operation.id,
        source_id=source.id,
        capability="news",
        requested_start=NOW - timedelta(days=7),
        requested_end=NOW,
        status="running",
        max_attempts=3,
    )

    db_session.add(unit)
    db_session.flush()

    attempt = EconomicImportAttempt(
        unit_id=unit.id,
        attempt_number=1,
        execution_token=uuid4(),
        status="running",
        started_at=NOW,
    )

    db_session.add(attempt)
    db_session.flush()

    return {
        "source": source,
        "operation": operation,
        "unit": unit,
        "attempt": attempt,
    }


def make_article() -> EconomicNewsArticleContract:
    """Gumawa ng synthetic economic news article."""

    return EconomicNewsArticleContract(
        headline="Federal Reserve publishes policy update",
        category=EconomicNewsCategory.MONETARY_POLICY,
        description="Synthetic monetary policy test article.",
        provenance=EconomicProvenance(
            provider_code="test_news_provider",
            publisher="Test Publisher",
            external_id="article-001",
            source_url="https://example.com/article-001",
            retrieved_at=NOW,
            published_at=EconomicTimestamp(
                value=NOW - timedelta(minutes=30),
                precision=TimestampPrecision.MINUTE,
            ),
        ),
    )


def append_article(
    repository,
    context,
    *,
    article_key="article-001",
    article=None,
):
    """Mag-save ng article gamit ang test context."""

    return repository.append_article(
        source_id=context["source"].id,
        import_attempt_id=context["attempt"].id,
        article_key=article_key,
        article=(article if article is not None else make_article()),
    )


class TestEconomicNewsRepository:
    """Mga integration test para sa economic news repository."""

    def test_insert_article(
        self,
        db_session,
        news_context,
    ):
        """Dapat ma-save ang bagong news article."""

        repository = EconomicNewsRepository(db_session)

        article, created = append_article(
            repository,
            news_context,
        )

        assert created is True
        assert article.article_key == "article-001"
        assert article.category == "monetary_policy"
        assert article.publisher == "Test Publisher"
        assert article.source_url == ("https://example.com/article-001")
        assert len(article.content_hash) == 64

    def test_get_by_id(
        self,
        db_session,
        news_context,
    ):
        """Dapat makuha ang article gamit ang database ID."""

        repository = EconomicNewsRepository(db_session)

        inserted, _ = append_article(
            repository,
            news_context,
        )

        result = repository.get_by_id(inserted.id)

        assert result is not None
        assert result.id == inserted.id

    def test_get_by_key(
        self,
        db_session,
        news_context,
    ):
        """Dapat makuha ang article gamit ang unique key."""

        repository = EconomicNewsRepository(db_session)

        inserted, _ = append_article(
            repository,
            news_context,
        )

        result = repository.get_by_key(
            news_context["source"].id,
            "article-001",
        )

        assert result is not None
        assert result.id == inserted.id

    def test_duplicate_article(
        self,
        db_session,
        news_context,
    ):
        """Hindi dapat madoble ang parehong article."""

        repository = EconomicNewsRepository(db_session)

        first, _ = append_article(
            repository,
            news_context,
        )

        duplicate, created = append_article(
            repository,
            news_context,
        )

        assert created is False
        assert duplicate.id == first.id

        articles = repository.list_articles(source_id=news_context["source"].id)

        assert len(articles) == 1

    def test_duplicate_with_later_retrieval(
        self,
        db_session,
        news_context,
    ):
        """Hindi bagong article ang muling pag-download."""

        repository = EconomicNewsRepository(db_session)

        first, _ = append_article(
            repository,
            news_context,
        )

        article = make_article()

        later = replace(
            article,
            provenance=replace(
                article.provenance,
                retrieved_at=NOW + timedelta(hours=1),
            ),
        )

        duplicate, created = append_article(
            repository,
            news_context,
            article=later,
        )

        assert created is False
        assert duplicate.id == first.id
        assert duplicate.retrieved_at == NOW

    def test_conflicting_article_content(
        self,
        db_session,
        news_context,
    ):
        """Dapat tanggihan ang conflicting article content."""

        repository = EconomicNewsRepository(db_session)

        first, _ = append_article(
            repository,
            news_context,
        )

        changed = replace(
            make_article(),
            headline="Changed policy update headline",
        )

        with pytest.raises(EconomicDataConflictError):
            append_article(
                repository,
                news_context,
                article=changed,
            )

        assert first.headline == ("Federal Reserve publishes policy update")

    def test_filter_by_category(
        self,
        db_session,
        news_context,
    ):
        """Dapat makapag-filter gamit ang economic category."""

        repository = EconomicNewsRepository(db_session)

        first, _ = append_article(
            repository,
            news_context,
        )

        article = make_article()

        inflation = replace(
            article,
            headline="Synthetic inflation announcement",
            category=EconomicNewsCategory.INFLATION,
            provenance=replace(
                article.provenance,
                external_id="article-002",
                source_url="https://example.com/article-002",
            ),
        )

        append_article(
            repository,
            news_context,
            article_key="article-002",
            article=inflation,
        )

        results = repository.list_articles(
            source_id=news_context["source"].id,
            category=EconomicNewsCategory.MONETARY_POLICY,
        )

        assert len(results) == 1
        assert results[0].id == first.id

    def test_filter_by_source(
        self,
        db_session,
        news_context,
    ):
        """Dapat ma-filter ang articles gamit ang source ID."""

        repository = EconomicNewsRepository(db_session)

        inserted, _ = append_article(
            repository,
            news_context,
        )

        results = repository.list_articles(source_id=news_context["source"].id)

        assert len(results) == 1
        assert results[0].id == inserted.id

        assert repository.list_articles(source_id=-1) == []

    def test_filter_by_publication_range(
        self,
        db_session,
        news_context,
    ):
        """Dapat ma-filter gamit ang publication time range."""

        repository = EconomicNewsRepository(db_session)

        inserted, _ = append_article(
            repository,
            news_context,
        )

        results = repository.list_articles(
            source_id=news_context["source"].id,
            published_from=NOW - timedelta(hours=1),
            published_before=NOW,
        )

        assert len(results) == 1
        assert results[0].id == inserted.id

        excluded = repository.list_articles(
            source_id=news_context["source"].id,
            published_from=NOW,
        )

        assert excluded == []

    def test_preserve_date_only_publication(
        self,
        db_session,
        news_context,
    ):
        """Hindi dapat gumawa ng pekeng exact timestamp."""

        repository = EconomicNewsRepository(db_session)

        article = make_article()

        date_only = replace(
            article,
            provenance=replace(
                article.provenance,
                published_at=EconomicTimestamp(
                    value=date(2026, 2, 11),
                    precision=TimestampPrecision.DATE_ONLY,
                ),
            ),
        )

        inserted, created = append_article(
            repository,
            news_context,
            article=date_only,
        )

        assert created is True
        assert inserted.published_at is None
        assert inserted.published_date == date(2026, 2, 11)
        assert inserted.published_precision == "date_only"

        # Hindi kasama ang date-only sa exact-time filter.
        results = repository.list_articles(
            source_id=news_context["source"].id,
            published_from=NOW - timedelta(days=1),
        )

        assert results == []

    def test_preserve_unknown_publication_time(
        self,
        db_session,
        news_context,
    ):
        """Dapat manatiling unknown ang missing publication time."""

        repository = EconomicNewsRepository(db_session)

        article = make_article()

        unknown = replace(
            article,
            provenance=replace(
                article.provenance,
                published_at=EconomicTimestamp(),
            ),
        )

        inserted, _ = append_article(
            repository,
            news_context,
            article=unknown,
        )

        assert inserted.published_at is None
        assert inserted.published_date is None
        assert inserted.published_precision == "unknown"
        assert inserted.retrieved_at == NOW

    def test_reject_wrong_provider(
        self,
        db_session,
        news_context,
    ):
        """Dapat tanggihan ang mismatched source provider."""

        repository = EconomicNewsRepository(db_session)

        article = make_article()

        invalid = replace(
            article,
            provenance=replace(
                article.provenance,
                provider_code="different_provider",
            ),
        )

        with pytest.raises(InvalidEconomicContractError):
            append_article(
                repository,
                news_context,
                article=invalid,
            )

    def test_reject_inactive_source(
        self,
        db_session,
        news_context,
    ):
        """Hindi dapat tumanggap mula sa inactive source."""

        repository = EconomicNewsRepository(db_session)

        news_context["source"].is_active = False
        db_session.flush()

        with pytest.raises(InvalidEconomicContractError):
            append_article(
                repository,
                news_context,
            )

    def test_reject_wrong_capability(
        self,
        db_session,
        news_context,
    ):
        """News capability lamang ang maaaring mag-save."""

        repository = EconomicNewsRepository(db_session)

        news_context["unit"].capability = "calendar"
        db_session.flush()

        with pytest.raises(InvalidEconomicContractError):
            append_article(
                repository,
                news_context,
            )

    @pytest.mark.parametrize(
        "article_key",
        [
            "",
            "   ",
            "a" * 129,
        ],
    )
    def test_reject_invalid_article_key(
        self,
        db_session,
        news_context,
        article_key,
    ):
        """Dapat tanggihan ang invalid article identity."""

        repository = EconomicNewsRepository(db_session)

        with pytest.raises(InvalidEconomicContractError):
            append_article(
                repository,
                news_context,
                article_key=article_key,
            )

    @pytest.mark.parametrize(
        "limit",
        [0, -1, 1001],
    )
    def test_reject_invalid_limit(
        self,
        db_session,
        limit,
    ):
        """Dapat bounded ang bilang ng retrieved articles."""

        repository = EconomicNewsRepository(db_session)

        with pytest.raises(ValueError):
            repository.list_articles(limit=limit)

    def test_reject_invalid_publication_range(
        self,
        db_session,
    ):
        """Dapat tama ang simula at dulo ng date range."""

        repository = EconomicNewsRepository(db_session)

        with pytest.raises(ValueError):
            repository.list_articles(
                published_from=NOW,
                published_before=NOW,
            )

    def test_reject_naive_publication_datetime(
        self,
        db_session,
    ):
        """Dapat timezone-aware ang publication filters."""

        repository = EconomicNewsRepository(db_session)

        with pytest.raises(ValueError):
            repository.list_articles(
                published_from=datetime(2026, 2, 11),
            )
