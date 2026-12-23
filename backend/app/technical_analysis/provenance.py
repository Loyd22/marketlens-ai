"""Deterministic data provenance for technical analysis."""

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from app.market_data.contracts import Timeframe
from app.technical_analysis.contracts import (
    AnalysisCandle,
    AnalysisDataset,
    AnalysisSpec,
)
from app.technical_analysis.engine import CALCULATION_VERSION

FINGERPRINT_VERSION = "1.0.0"


@dataclass(frozen=True, slots=True)
class AnalysisProvenance:
    """Naglalaman ng pagkakakilanlan ng data na ginamit sa analysis."""

    input_fingerprint: str
    output_fingerprint: str
    fingerprint_version: str
    calculation_version: str

    input_candle_count: int
    warmup_candle_count: int
    output_candle_count: int

    first_input_open_time: datetime | None
    last_input_open_time: datetime | None

    computed_at: datetime

    snapshot_mode: str = "repeatable_read"
    revision_policy: str = "latest_canonical"


def _canonical_decimal(value: Decimal) -> str:
    """Ginagawang consistent ang Decimal nang hindi gumagamit ng float."""

    result = format(value, "f")

    if "." in result:
        result = result.rstrip("0").rstrip(".")

    return result


def _serialize_timestamp(value: datetime) -> str:
    """Ginagawang consistent na UTC string ang timestamp."""

    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Fingerprint timestamps must be timezone-aware.")

    return value.astimezone(UTC).isoformat(timespec="microseconds")


def _serialize_candle(
    candle: AnalysisCandle,
) -> dict[str, str | int | bool | None]:
    """Kinukuha ang mahahalagang candle fields para sa fingerprint."""

    return {
        "open_time": _serialize_timestamp(candle.open_time),
        "open": _canonical_decimal(candle.open),
        "high": _canonical_decimal(candle.high),
        "low": _canonical_decimal(candle.low),
        "close": _canonical_decimal(candle.close),
        "is_complete": candle.is_complete,
        "revision_number": candle.revision_number,
    }


def _build_fingerprint(
    *,
    series_id: int,
    timeframe: Timeframe,
    candles: tuple[AnalysisCandle, ...],
) -> str:
    """Gumagawa ng deterministic SHA-256 fingerprint ng candle data."""

    payload = {
        "fingerprint_version": FINGERPRINT_VERSION,
        "series_id": series_id,
        "timeframe": timeframe.value,
        "candles": [_serialize_candle(candle) for candle in candles],
    }

    serialized = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )

    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def build_analysis_provenance(
    dataset: AnalysisDataset,
    spec: AnalysisSpec,
    *,
    computed_at: datetime,
) -> AnalysisProvenance:
    """Binubuo ang provenance ng validated analysis dataset."""

    warmup_candles = tuple(
        candle for candle in dataset.candles if candle.open_time < spec.start
    )

    output_candles = tuple(
        candle
        for candle in dataset.candles
        if spec.start <= candle.open_time < spec.end
    )

    input_fingerprint = _build_fingerprint(
        series_id=dataset.series_id,
        timeframe=dataset.timeframe,
        candles=dataset.candles,
    )

    output_fingerprint = _build_fingerprint(
        series_id=dataset.series_id,
        timeframe=dataset.timeframe,
        candles=output_candles,
    )

    return AnalysisProvenance(
        input_fingerprint=input_fingerprint,
        output_fingerprint=output_fingerprint,
        fingerprint_version=FINGERPRINT_VERSION,
        calculation_version=CALCULATION_VERSION,
        input_candle_count=len(dataset.candles),
        warmup_candle_count=len(warmup_candles),
        output_candle_count=len(output_candles),
        first_input_open_time=(
            dataset.candles[0].open_time if dataset.candles else None
        ),
        last_input_open_time=(
            dataset.candles[-1].open_time if dataset.candles else None
        ),
        computed_at=computed_at.astimezone(UTC),
    )
