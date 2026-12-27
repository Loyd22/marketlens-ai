"""Persistence operations para sa economic data providers."""

import re

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.economic_context.exceptions import (
    EconomicDataConflictError,
    InvalidEconomicContractError,
)
from app.models.economic_context import EconomicSource


class EconomicSourceRepository:
    """Namamahala sa economic provider identities."""

    MAX_QUERY_LIMIT = 100

    def __init__(self, session: Session) -> None:
        """Tinatanggap ang session mula sa caller."""

        self.session = session

    def get_by_id(
        self,
        source_id: int,
    ) -> EconomicSource | None:
        """Hinahanap ang provider gamit ang primary key."""

        return self.session.get(
            EconomicSource,
            source_id,
        )

    def get_by_code(
        self,
        code: str,
    ) -> EconomicSource | None:
        """Hinahanap ang provider gamit ang unique code."""

        statement = select(EconomicSource).where(EconomicSource.code == code)

        return self.session.scalar(statement)

    def list_active(
        self,
        *,
        limit: int = 100,
    ) -> list[EconomicSource]:
        """Kinukuha ang bounded list ng active providers."""

        if type(limit) is not int or not 1 <= limit <= self.MAX_QUERY_LIMIT:
            raise InvalidEconomicContractError("Limit must be between 1 and 100")

        statement = (
            select(EconomicSource)
            .where(EconomicSource.is_active.is_(True))
            .order_by(EconomicSource.code.asc())
            .limit(limit)
        )

        return list(self.session.scalars(statement).all())

    def register(
        self,
        *,
        code: str,
        name: str,
        website_url: str | None = None,
    ) -> tuple[EconomicSource, bool]:
        """Nagreregister ng provider nang walang duplicate."""

        # Vina-validate ang stable provider code.
        if not isinstance(code, str):
            raise InvalidEconomicContractError("Provider code must be a string")

        if len(code) > 50 or not re.fullmatch(r"[a-z][a-z0-9_]*", code):
            raise InvalidEconomicContractError("Invalid economic provider code")

        # Vina-validate ang provider name.
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 150:
            raise InvalidEconomicContractError("Invalid economic provider name")

        name = name.strip()

        # Hindi pinapayagan ang blank optional website.
        if website_url is not None:
            if not isinstance(website_url, str) or not website_url.strip():
                raise InvalidEconomicContractError("Invalid provider website")

            website_url = website_url.strip()

        # Iniiwasan ang duplicate insert sa database level.
        statement = (
            pg_insert(EconomicSource)
            .values(
                code=code,
                name=name,
                website_url=website_url,
                is_active=False,
            )
            .on_conflict_do_nothing(
                index_elements=["code"],
            )
            .returning(EconomicSource.id)
        )

        inserted_id = self.session.scalar(statement)

        if inserted_id is not None:
            source = self.get_by_id(inserted_id)

            if source is None:
                raise RuntimeError("Inserted economic source could not be loaded")

            return source, True

        # Kinukuha ang existing provider kapag duplicate ang code.
        existing = self.get_by_code(code)

        if existing is None:
            raise EconomicDataConflictError(
                "Existing economic source could not be resolved"
            )

        # Hindi tahimik na ino-overwrite ang provider metadata.
        if existing.name != name or existing.website_url != website_url:
            raise EconomicDataConflictError(
                "Provider code already exists with different metadata"
            )

        return existing, False

    def set_active(
        self,
        *,
        source_id: int,
        is_active: bool,
    ) -> EconomicSource:
        """Ina-update ang activation status ng registered provider."""

        if not isinstance(is_active, bool):
            raise InvalidEconomicContractError("is_active must be a boolean")

        statement = (
            select(EconomicSource)
            .where(EconomicSource.id == source_id)
            .with_for_update()
        )

        source = self.session.scalar(statement)

        if source is None:
            raise InvalidEconomicContractError("Economic source does not exist")

        source.is_active = is_active

        self.session.flush()

        return source
