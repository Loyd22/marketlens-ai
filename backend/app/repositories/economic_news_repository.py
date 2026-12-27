"""Persistence repository for economic news articles."""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.economic_context.contracts import (
    EconomicNewsArticle as EconomicNewsArticleContract,
)
from app.economic_context.contracts import (
    EconomicNewsCategory,
)
from app.economic_context.exceptions import (
    EconomicDataConflictError,
    InvalidEconomicContractError,
)
from app.models.economic_context import EconomicNewsArticle
from app.repositories.economic_persistence_utils import (
    calculate_content_hash,
    provenance_columns,
    require_import_source,
)


class EconomicNewsRepository:
    """Namamahala sa persistence at retrieval ng economic news."""

    def __init__(self, session: Session) -> None:
        """Tanggapin ang kasalukuyang database session."""

        self.session = session

    def get_by_id(
        self,
        article_id: int,
    ) -> EconomicNewsArticle | None:
        """Kunin ang news article gamit ang database ID."""

        return self.session.get(
            EconomicNewsArticle,
            article_id,
        )

    def get_by_key(
        self,
        source_id: int,
        article_key: str,
    ) -> EconomicNewsArticle | None:
        """Hanapin ang article gamit ang unique identity nito."""

        statement = select(EconomicNewsArticle).where(
            EconomicNewsArticle.source_id == source_id,
            EconomicNewsArticle.article_key == article_key,
        )

        return self.session.scalar(statement)

    def _validate_article_key(
        self,
        article_key: str,
    ) -> str:
        """Tiyaking valid ang pagkakakilanlan ng news article."""

        if not isinstance(article_key, str):
            raise InvalidEconomicContractError("Article key must be a string.")

        normalized = article_key.strip()

        if not normalized or len(normalized) > 128:
            raise InvalidEconomicContractError(
                "Article key must contain 1 to 128 characters."
            )

        return normalized

    def append_article(
        self,
        *,
        source_id: int,
        import_attempt_id: int,
        article_key: str,
        article: EconomicNewsArticleContract,
    ) -> tuple[EconomicNewsArticle, bool]:
        """Mag-save ng article nang walang duplicate o overwrite."""

        article_key = self._validate_article_key(article_key)

        source_url = article.provenance.source_url

        if source_url is None or not source_url.startswith(("https://", "http://")):
            raise InvalidEconomicContractError(
                "Economic news requires a valid source URL."
            )

        # Tiyaking galing sa tamang source at news import attempt.
        require_import_source(
            self.session,
            source_id=source_id,
            import_attempt_id=import_attempt_id,
            provider_code=article.provenance.provider_code,
            allowed_capabilities=frozenset({"news"}),
        )

        # Ihanda ang article content at source information.
        payload = {
            "headline": article.headline,
            "category": article.category.value,
            "description": article.description,
            **provenance_columns(article.provenance),
        }

        content_hash = calculate_content_hash(
            "economic_news_article",
            payload,
        )

        # Atomic insert para maiwasan ang duplicate articles.
        statement = (
            insert(EconomicNewsArticle)
            .values(
                source_id=source_id,
                import_attempt_id=import_attempt_id,
                article_key=article_key,
                content_hash=content_hash,
                **payload,
            )
            .on_conflict_do_nothing(constraint="uq_economic_news_articles_identity")
            .returning(EconomicNewsArticle.id)
        )

        inserted_id = self.session.scalar(statement)

        # True kapag bagong article ang na-save.
        if inserted_id is not None:
            inserted = self.get_by_id(inserted_id)

            if inserted is None:
                raise RuntimeError(
                    "Inserted economic news article could not be loaded."
                )

            return inserted, True

        # Hanapin ang existing article kapag may conflict.
        existing = self.get_by_key(
            source_id,
            article_key,
        )

        if existing is None:
            raise EconomicDataConflictError(
                "Conflicting economic news article could not be loaded."
            )

        # Parehong identity pero magkaibang content.
        if existing.content_hash != content_hash:
            raise EconomicDataConflictError(
                "Economic news article already exists with different content."
            )

        # False kapag existing at identical ang article.
        return existing, False

    def list_articles(
        self,
        *,
        category: EconomicNewsCategory | None = None,
        source_id: int | None = None,
        published_from: datetime | None = None,
        published_before: datetime | None = None,
        limit: int = 100,
    ) -> list[EconomicNewsArticle]:
        """Kunin at i-filter ang stored economic news articles."""

        if limit < 1 or limit > 1000:
            raise ValueError("Limit must be between 1 and 1000.")

        if published_from is not None:
            if published_from.utcoffset() is None:
                raise ValueError("published_from must be timezone-aware.")

            published_from = published_from.astimezone(UTC)

        if published_before is not None:
            if published_before.utcoffset() is None:
                raise ValueError("published_before must be timezone-aware.")

            published_before = published_before.astimezone(UTC)

        if (
            published_from is not None
            and published_before is not None
            and published_from >= published_before
        ):
            raise ValueError("Publication date range is invalid.")

        statement = select(EconomicNewsArticle)

        # Optional category filtering.
        if category is not None:
            statement = statement.where(EconomicNewsArticle.category == category.value)

        # Optional source filtering.
        if source_id is not None:
            statement = statement.where(EconomicNewsArticle.source_id == source_id)

        # I-filter lamang ang articles na may exact publication time.
        if published_from is not None:
            statement = statement.where(
                EconomicNewsArticle.published_at >= published_from
            )

        if published_before is not None:
            statement = statement.where(
                EconomicNewsArticle.published_at < published_before
            )

        # Unahin ang timestamped articles, kasunod ang date-only.
        statement = statement.order_by(
            EconomicNewsArticle.published_at.desc().nulls_last(),
            EconomicNewsArticle.published_date.desc().nulls_last(),
            EconomicNewsArticle.retrieved_at.desc(),
            EconomicNewsArticle.id.desc(),
        ).limit(limit)

        return list(self.session.scalars(statement).all())
