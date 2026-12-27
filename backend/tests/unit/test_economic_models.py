"""Unit tests para sa economic SQLAlchemy model metadata."""

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import configure_mappers
from sqlalchemy.schema import CreateIndex, CreateTable

from app.models import Base

ECONOMIC_TABLES = (
    "economic_sources",
    "economic_events",
    "economic_event_versions",
    "economic_observations",
    "economic_observation_versions",
    "economic_news_articles",
    "economic_refresh_operations",
    "economic_refresh_units",
    "economic_import_attempts",
)


@pytest.mark.parametrize("table_name", ECONOMIC_TABLES)
def test_economic_table_is_registered(
    table_name: str,
) -> None:
    """Tinitiyak na registered sa Base metadata ang table."""

    assert table_name in Base.metadata.tables


@pytest.mark.parametrize("table_name", ECONOMIC_TABLES)
def test_economic_table_compiles(
    table_name: str,
) -> None:
    """Tinitiyak na compilable ang PostgreSQL table definition."""

    table = Base.metadata.tables[table_name]

    sql = str(
        CreateTable(table).compile(
            dialect=postgresql.dialect(),
        )
    )

    assert f"CREATE TABLE {table_name}" in sql
    assert "PRIMARY KEY" in sql


def test_model_relationships_configure() -> None:
    """Tinitiyak na nare-resolve ang SQLAlchemy relationships."""

    configure_mappers()


def test_observation_identity_handles_null_period() -> None:
    """Tinitiyak na protected ang nullable observation identity."""

    table = Base.metadata.tables["economic_observations"]

    sql = str(
        CreateTable(table).compile(
            dialect=postgresql.dialect(),
        )
    )

    assert "UNIQUE NULLS NOT DISTINCT" in sql


def test_single_active_refresh_index() -> None:
    """Tinitiyak na defined ang single-active-operation index."""

    table = Base.metadata.tables["economic_refresh_operations"]

    index = next(
        index
        for index in table.indexes
        if index.name == "uq_economic_refresh_single_active"
    )

    sql = str(
        CreateIndex(index).compile(
            dialect=postgresql.dialect(),
        )
    )

    assert index.unique is True
    assert "WHERE" in sql
    assert "'retry_wait'" in sql


def test_news_source_url_is_required() -> None:
    """Tinitiyak na required ang original news source URL."""

    table = Base.metadata.tables["economic_news_articles"]

    assert table.columns.source_url.nullable is False


def test_economic_value_precision() -> None:
    """Tinitiyak ang approved numerical precision at scale."""

    table = Base.metadata.tables["economic_observation_versions"]

    numeric_type = table.columns.value.type

    assert numeric_type.precision == 24
    assert numeric_type.scale == 8


def test_observation_version_foreign_keys() -> None:
    """Tinitiyak ang required observation at import relationships."""

    table = Base.metadata.tables["economic_observation_versions"]

    targets = {foreign_key.target_fullname for foreign_key in table.foreign_keys}

    assert targets == {
        "economic_observations.id",
        "economic_import_attempts.id",
    }

    assert all(foreign_key.ondelete == "RESTRICT" for foreign_key in table.foreign_keys)


def test_existing_market_data_models_remain_registered() -> None:
    """Tinitiyak na registered pa rin ang existing market models."""

    expected = {
        "instruments",
        "market_data_sources",
        "market_data_series",
        "market_candles",
        "market_candle_revisions",
        "market_data_imports",
        "historical_ingestion_operations",
        "historical_ingestion_windows",
        "research_jobs",
        "research_reports",
    }

    assert expected.issubset(Base.metadata.tables)
