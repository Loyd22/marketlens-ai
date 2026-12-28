"""Shared utilities for economic context persistence."""

import hashlib
import json
from datetime import date, datetime
from decimal import Decimal, localcontext
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.economic_context.contracts import (
    EconomicEvent,
    EconomicNewsArticle,
    EconomicObservation,
    EconomicProvenance,
    EconomicTimestamp,
)
from app.economic_context.exceptions import (
    InvalidEconomicContractError,
)
from app.models.economic_context import EconomicSource
from app.models.economic_refresh import (
    EconomicImportAttempt,
    EconomicRefreshOperation,
    EconomicRefreshUnit,
)


def validate_version_key(version_key: str) -> str:
    """Siguraduhin na valid ang pagkakakilanlan ng version."""

    if not isinstance(version_key, str):
        raise InvalidEconomicContractError("Version key must be a string.")

    normalized = version_key.strip()

    if not normalized or len(normalized) > 128:
        raise InvalidEconomicContractError(
            "Version key must contain 1 to 128 characters."
        )

    return normalized


def timestamp_columns(
    prefix: str,
    timestamp: EconomicTimestamp,
) -> dict[str, Any]:
    """I-convert ang timestamp contract sa database columns."""

    value = timestamp.value

    return {
        f"{prefix}_at": (value if isinstance(value, datetime) else None),
        f"{prefix}_date": (
            value
            if isinstance(value, date) and not isinstance(value, datetime)
            else None
        ),
        f"{prefix}_precision": timestamp.precision.value,
    }


def provenance_columns(
    provenance: EconomicProvenance,
) -> dict[str, Any]:
    """Ihanda ang impormasyon tungkol sa pinagmulan ng data."""

    if len(provenance.publisher) > 200:
        raise InvalidEconomicContractError("Publisher exceeds 200 characters.")

    if provenance.external_id is not None and len(provenance.external_id) > 255:
        raise InvalidEconomicContractError("External ID exceeds 255 characters.")

    if provenance.source_version is not None and len(provenance.source_version) > 128:
        raise InvalidEconomicContractError("Source version exceeds 128 characters.")

    if provenance.source_url is not None:
        try:
            parsed = urlsplit(provenance.source_url)

            if (
                parsed.scheme not in {"http", "https"}
                or not parsed.hostname
                or parsed.username is not None
                or parsed.password is not None
            ):
                raise ValueError("Invalid source URL")

            # Tinitiyak na valid din ang optional port.
            _ = parsed.port

        except ValueError as exc:
            raise InvalidEconomicContractError("Invalid economic source URL.") from exc

    return {
        "publisher": provenance.publisher,
        "external_id": provenance.external_id,
        "source_url": provenance.source_url,
        "source_version": provenance.source_version,
        "provider_seen_at": provenance.provider_seen_at,
        "retrieved_at": provenance.retrieved_at,
        **timestamp_columns(
            "published",
            provenance.published_at,
        ),
    }


def validate_numeric_value(value: Decimal) -> Decimal:
    """Pigilan ang overflow at tahimik na rounding ng database."""

    if not value.is_finite():
        raise InvalidEconomicContractError("Economic value must be finite.")

    # NUMERIC(24, 8): hanggang 16 digits bago ang decimal.
    if value.copy_abs() >= Decimal("10000000000000000"):
        raise InvalidEconomicContractError("Economic value exceeds database precision.")

    with localcontext() as context:
        context.prec = 40

        normalized = value.quantize(Decimal("0.00000001"))

    if normalized != value:
        raise InvalidEconomicContractError(
            "Economic value cannot be stored without rounding."
        )

    # Iisang representation para sa positive at negative zero.
    if normalized.is_zero():
        return Decimal("0.00000000")

    return normalized


def serialize_hash_value(value: Any) -> str:
    """Gawing deterministic ang special JSON values."""

    if isinstance(value, (datetime, date)):
        return value.isoformat()

    if isinstance(value, Decimal):
        return format(value, "f")

    raise TypeError(f"Unsupported hash value: {type(value).__name__}")


def calculate_content_hash(
    record_type: str,
    payload: dict[str, Any],
) -> str:
    """Gumawa ng SHA-256 fingerprint ng economic content."""

    # Hindi bagong revision ang pagbabago ng retrieval metadata.
    stable_payload = {
        key: value
        for key, value in payload.items()
        if key
        not in {
            "retrieved_at",
            "provider_seen_at",
            "import_attempt_id",
        }
    }

    serialized = json.dumps(
        {
            "schema_version": 1,
            "record_type": record_type,
            "content": stable_payload,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
        default=serialize_hash_value,
    )

    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def require_import_source(
    session: Session,
    *,
    source_id: int,
    import_attempt_id: int,
    provider_code: str,
    allowed_capabilities: frozenset[str],
) -> EconomicSource:
    """Tiyaking tama ang source at aktibong import attempt."""

    statement = (
        select(EconomicSource)
        .join(
            EconomicRefreshUnit,
            EconomicRefreshUnit.source_id == EconomicSource.id,
        )
        .join(
            EconomicImportAttempt,
            EconomicImportAttempt.unit_id == EconomicRefreshUnit.id,
        )
        .join(
            EconomicRefreshOperation,
            EconomicRefreshOperation.id == EconomicRefreshUnit.operation_id,
        )
        .where(
            EconomicSource.id == source_id,
            EconomicSource.code == provider_code,
            EconomicSource.is_active.is_(True),
            EconomicImportAttempt.id == import_attempt_id,
            EconomicImportAttempt.status == "running",
            EconomicRefreshUnit.status == "running",
            EconomicRefreshOperation.status == "running",
            EconomicRefreshUnit.capability.in_(allowed_capabilities),
        )
    )

    source = session.scalar(statement)

    if source is None:
        raise InvalidEconomicContractError(
            "Invalid source or import attempt for economic data."
        )

    return source


def build_event_version_payload(
    event: EconomicEvent,
) -> dict[str, Any]:
    """Ihanda ang standardized content ng economic event version."""

    return {
        "title": event.title,
        "status": event.status.value,
        **timestamp_columns(
            "scheduled",
            event.scheduled_at,
        ),
        **timestamp_columns(
            "released",
            event.released_at,
        ),
        **provenance_columns(event.provenance),
    }


def build_observation_version_payload(
    observation: EconomicObservation,
) -> dict[str, Any]:
    """Ihanda ang validated content ng economic observation."""

    return {
        "value": validate_numeric_value(observation.value),
        **provenance_columns(observation.provenance),
    }


def build_news_article_payload(
    article: EconomicNewsArticle,
) -> dict[str, Any]:
    """Ihanda ang standardized content ng economic news."""

    return {
        "headline": article.headline,
        "category": article.category.value,
        "description": article.description,
        **provenance_columns(article.provenance),
    }
