"""SQLAlchemy models para sa economic information at provenance."""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base
from app.models.economic_refresh import EconomicImportAttempt

# ============================================================
# Shared constraints
# ============================================================


def timestamp_precision_constraint(
    prefix: str,
) -> CheckConstraint:
    """Sinisigurong consistent ang timestamp at precision."""

    return CheckConstraint(
        f"("
        f"{prefix}_precision = 'unknown' "
        f"AND {prefix}_at IS NULL "
        f"AND {prefix}_date IS NULL"
        f") OR ("
        f"{prefix}_precision = 'date_only' "
        f"AND {prefix}_at IS NULL "
        f"AND {prefix}_date IS NOT NULL"
        f") OR ("
        f"{prefix}_precision = 'minute' "
        f"AND {prefix}_at IS NOT NULL "
        f"AND {prefix}_date IS NULL "
        f"AND date_trunc('minute', {prefix}_at) = {prefix}_at"
        f") OR ("
        f"{prefix}_precision = 'second' "
        f"AND {prefix}_at IS NOT NULL "
        f"AND {prefix}_date IS NULL "
        f"AND date_trunc('second', {prefix}_at) = {prefix}_at"
        f")",
        name=f"valid_{prefix}_precision",
    )


def content_hash_constraint() -> CheckConstraint:
    """Sinisigurong valid SHA-256 format ang content hash."""

    return CheckConstraint(
        "content_hash ~ '^[0-9a-f]{64}$'",
        name="valid_content_hash",
    )


# ============================================================
# Shared model fields
# ============================================================


class EconomicIdentityMixin:
    """Nagbibigay ng BIGINT primary key sa economic models."""

    id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(),
        primary_key=True,
    )


class EconomicCreatedAtMixin:
    """Nagbibigay ng record creation timestamp."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class EconomicProvenanceMixin:
    """Naglalaman ng common economic source information."""

    publisher: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
    )

    external_id: Mapped[str | None] = mapped_column(
        String(255),
    )

    source_url: Mapped[str | None] = mapped_column(Text)

    source_version: Mapped[str | None] = mapped_column(
        String(128),
    )

    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
    )

    published_date: Mapped[date | None] = mapped_column(Date)

    published_precision: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default=text("'unknown'"),
    )

    provider_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
    )

    retrieved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    content_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )


# ============================================================
# Economic sources
# ============================================================


class EconomicSource(
    EconomicIdentityMixin,
    EconomicCreatedAtMixin,
    Base,
):
    """Nag-iimbak ng registered economic data providers."""

    __tablename__ = "economic_sources"

    __table_args__ = (
        CheckConstraint(
            "code ~ '^[a-z][a-z0-9_]*$'",
            name="valid_code",
        ),
        CheckConstraint(
            "name ~ '[^[:space:]]'",
            name="nonempty_name",
        ),
    )

    code: Mapped[str] = mapped_column(
        String(50),
        unique=True,
        nullable=False,
    )

    name: Mapped[str] = mapped_column(
        String(150),
        nullable=False,
    )

    website_url: Mapped[str | None] = mapped_column(Text)

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
    )


# ============================================================
# Economic events
# ============================================================


class EconomicEvent(
    EconomicIdentityMixin,
    EconomicCreatedAtMixin,
    Base,
):
    """Nag-iimbak ng stable economic event identity."""

    __tablename__ = "economic_events"

    __table_args__ = (
        CheckConstraint(
            "event_key ~ '[^[:space:]]'",
            name="nonempty_event_key",
        ),
        CheckConstraint(
            "country = 'US'",
            name="supported_country",
        ),
        CheckConstraint(
            "event_type IN ("
            "'cpi_release', "
            "'nfp_release', "
            "'fed_rate_decision', "
            "'fomc_statement'"
            ")",
            name="valid_event_type",
        ),
        CheckConstraint(
            "event_type NOT IN ('cpi_release', 'nfp_release') "
            "OR (reference_period IS NOT NULL "
            "AND EXTRACT(DAY FROM reference_period) = 1)",
            name="valid_monthly_period",
        ),
        Index(
            "uq_economic_events_monthly_identity",
            "country",
            "event_type",
            "reference_period",
            unique=True,
            postgresql_where=text("event_type IN ('cpi_release', 'nfp_release')"),
        ),
        Index(
            "ix_economic_events_country_type_period",
            "country",
            "event_type",
            "reference_period",
        ),
    )

    event_key: Mapped[str] = mapped_column(
        String(200),
        unique=True,
        nullable=False,
    )

    event_type: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
    )

    country: Mapped[str] = mapped_column(
        String(2),
        nullable=False,
    )

    reference_period: Mapped[date | None] = mapped_column(
        Date,
    )


# ============================================================
# Economic event versions
# ============================================================


class EconomicEventVersion(
    EconomicIdentityMixin,
    EconomicProvenanceMixin,
    Base,
):
    """Nag-iimbak ng historical event schedules at statuses."""

    __tablename__ = "economic_event_versions"

    __table_args__ = (
        UniqueConstraint(
            "event_id",
            "source_id",
            "version_key",
            name="uq_economic_event_versions_identity",
        ),
        CheckConstraint(
            "version_key ~ '[^[:space:]]'",
            name="nonempty_version_key",
        ),
        CheckConstraint(
            "title ~ '[^[:space:]]'",
            name="nonempty_title",
        ),
        CheckConstraint(
            "publisher ~ '[^[:space:]]'",
            name="nonempty_publisher",
        ),
        CheckConstraint(
            "status IN ('scheduled', 'released', 'postponed', 'cancelled')",
            name="valid_status",
        ),
        timestamp_precision_constraint("scheduled"),
        timestamp_precision_constraint("released"),
        timestamp_precision_constraint("published"),
        content_hash_constraint(),
        Index(
            "ix_economic_event_versions_schedule",
            "event_id",
            "scheduled_at",
        ),
        Index(
            "ix_economic_event_versions_source",
            "source_id",
        ),
        Index(
            "ix_economic_event_versions_import",
            "import_attempt_id",
        ),
    )

    event_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "economic_events.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    source_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "economic_sources.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    import_attempt_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "economic_import_attempts.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    version_key: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
    )

    title: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
    )

    scheduled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
    )

    scheduled_date: Mapped[date | None] = mapped_column(Date)

    scheduled_precision: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default=text("'unknown'"),
    )

    released_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
    )

    released_date: Mapped[date | None] = mapped_column(Date)

    released_precision: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default=text("'unknown'"),
    )

    # Mga parent records na konektado sa event version.
    event: Mapped[EconomicEvent] = relationship()
    source: Mapped[EconomicSource] = relationship()
    import_attempt: Mapped[EconomicImportAttempt] = relationship()


# ============================================================
# Economic observations
# ============================================================


class EconomicObservation(
    EconomicIdentityMixin,
    EconomicCreatedAtMixin,
    Base,
):
    """Nag-iimbak ng stable numerical observation identity."""

    __tablename__ = "economic_observations"

    __table_args__ = (
        UniqueConstraint(
            "event_id",
            "source_id",
            "indicator",
            "value_type",
            "reference_period",
            name="uq_economic_observations_identity",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "indicator IN ("
            "'cpi_mom', 'cpi_yoy', "
            "'core_cpi_mom', 'core_cpi_yoy', "
            "'nfp_change', "
            "'fed_rate_lower', 'fed_rate_upper'"
            ")",
            name="valid_indicator",
        ),
        CheckConstraint(
            "value_type IN ('actual', 'forecast', 'previous')",
            name="valid_value_type",
        ),
        CheckConstraint(
            "indicator IN ('fed_rate_lower', 'fed_rate_upper') "
            "OR (reference_period IS NOT NULL "
            "AND EXTRACT(DAY FROM reference_period) = 1)",
            name="valid_reference_period",
        ),
        Index(
            "ix_economic_observations_event_indicator",
            "event_id",
            "indicator",
            "value_type",
        ),
        Index(
            "ix_economic_observations_source",
            "source_id",
        ),
    )

    event_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "economic_events.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    source_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "economic_sources.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    indicator: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
    )

    value_type: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )

    reference_period: Mapped[date | None] = mapped_column(
        Date,
    )

    # Mga parent records ng numerical observation.
    event: Mapped[EconomicEvent] = relationship()
    source: Mapped[EconomicSource] = relationship()


# ============================================================
# Economic observation versions
# ============================================================


class EconomicObservationVersion(
    EconomicIdentityMixin,
    EconomicProvenanceMixin,
    Base,
):
    """Nag-iimbak ng numerical values at verified revisions."""

    __tablename__ = "economic_observation_versions"

    __table_args__ = (
        UniqueConstraint(
            "observation_id",
            "version_key",
            name="uq_economic_observation_versions_identity",
        ),
        CheckConstraint(
            "version_key ~ '[^[:space:]]'",
            name="nonempty_version_key",
        ),
        CheckConstraint(
            "publisher ~ '[^[:space:]]'",
            name="nonempty_publisher",
        ),
        CheckConstraint(
            "value NOT IN ('NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric)",
            name="finite_value",
        ),
        timestamp_precision_constraint("published"),
        content_hash_constraint(),
        Index(
            "ix_economic_observation_versions_publication",
            "observation_id",
            "published_at",
        ),
        Index(
            "ix_economic_observation_versions_import",
            "import_attempt_id",
        ),
    )

    observation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "economic_observations.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    import_attempt_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "economic_import_attempts.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    version_key: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
    )

    value: Mapped[Decimal] = mapped_column(
        Numeric(24, 8),
        nullable=False,
    )

    # Koneksyon sa observation identity at import attempt.
    observation: Mapped[EconomicObservation] = relationship()
    import_attempt: Mapped[EconomicImportAttempt] = relationship()


# ============================================================
# Economic news articles
# ============================================================


class EconomicNewsArticle(
    EconomicIdentityMixin,
    EconomicProvenanceMixin,
    Base,
):
    """Nag-iimbak ng authorized economic news metadata."""

    __tablename__ = "economic_news_articles"

    __table_args__ = (
        UniqueConstraint(
            "source_id",
            "article_key",
            name="uq_economic_news_articles_identity",
        ),
        CheckConstraint(
            "article_key ~ '[^[:space:]]'",
            name="nonempty_article_key",
        ),
        CheckConstraint(
            "headline ~ '[^[:space:]]'",
            name="nonempty_headline",
        ),
        CheckConstraint(
            "publisher ~ '[^[:space:]]'",
            name="nonempty_publisher",
        ),
        CheckConstraint(
            "source_url ~ '^https?://'",
            name="valid_source_url_scheme",
        ),
        CheckConstraint(
            "category IN ("
            "'inflation', 'employment', "
            "'monetary_policy', 'gold', 'other'"
            ")",
            name="valid_category",
        ),
        timestamp_precision_constraint("published"),
        content_hash_constraint(),
        Index(
            "ix_economic_news_articles_category_publication",
            "category",
            "published_at",
        ),
        Index(
            "ix_economic_news_articles_import",
            "import_attempt_id",
        ),
    )

    source_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "economic_sources.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    import_attempt_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "economic_import_attempts.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    article_key: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
    )

    headline: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    category: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
    )

    description: Mapped[str | None] = mapped_column(Text)

    # Required ang original source URL para sa news record.
    source_url: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    source: Mapped[EconomicSource] = relationship()
    import_attempt: Mapped[EconomicImportAttempt] = relationship()
