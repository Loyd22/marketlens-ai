"""Unit tests for technical analysis service orchestration."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import Mock

import pytest

from app.market_data.contracts import Timeframe
from app.schemas.market_data_query import SeriesMetadata
from app.services.technical_analysis_service import (
    AnalysisDataSnapshot,
    TechnicalAnalysisDataLoader,
    TechnicalAnalysisService,
    TechnicalAnalysisServiceResult,
)
from app.technical_analysis.contracts import (
    AnalysisAvailability,
    AnalysisCandle,
    AnalysisDataset,
    AnalysisSpec,
    SMAConfig,
)
from app.technical_analysis.engine import TechnicalAnalysisEngine
from app.technical_analysis.warmup import build_warmup_plan

BASE_TIME = datetime(2026, 1, 5, tzinfo=UTC)


@pytest.fixture
def spec() -> AnalysisSpec:
    """Gumagawa ng standard analysis request."""

    return AnalysisSpec(
        start=BASE_TIME + timedelta(minutes=5),
        end=BASE_TIME + timedelta(minutes=15),
        as_of=BASE_TIME + timedelta(minutes=15),
        indicators=(SMAConfig(period=2),),
    )


@pytest.fixture
def snapshot(spec) -> AnalysisDataSnapshot:
    """Gumagawa ng sample snapshot na hindi nangangailangan ng database."""

    candles = tuple(
        AnalysisCandle(
            series_id=1,
            timeframe=Timeframe.M5,
            open_time=BASE_TIME + timedelta(minutes=minute),
            open=Decimal("2000"),
            high=Decimal("2010"),
            low=Decimal("1990"),
            close=Decimal("2005"),
            is_complete=True,
            revision_number=1,
        )
        for minute in (0, 5, 10)
    )

    return AnalysisDataSnapshot(
        series=Mock(spec=SeriesMetadata),
        dataset=AnalysisDataset(
            series_id=1,
            timeframe=Timeframe.M5,
            candles=candles,
        ),
        warmup_plan=build_warmup_plan(
            spec.indicators,
            market_structure=spec.market_structure,
        ),
        warmup_has_more=False,
    )


def test_service_returns_complete_result(
    monkeypatch,
    snapshot,
    spec,
):
    """Tinitiyak na pinagsasama ng service ang analysis at provenance."""

    load_mock = Mock(return_value=snapshot)

    monkeypatch.setattr(
        TechnicalAnalysisDataLoader,
        "load",
        load_mock,
    )

    service = TechnicalAnalysisService(
        session_factory=Mock(),
    )

    result = service.calculate(
        series_id=1,
        timeframe=Timeframe.M5,
        spec=spec,
    )

    load_mock.assert_called_once_with(
        series_id=1,
        timeframe=Timeframe.M5,
        spec=spec,
    )

    assert isinstance(
        result,
        TechnicalAnalysisServiceResult,
    )

    assert result.series is snapshot.series
    assert result.analysis.series_id == 1
    assert result.analysis.timeframe == Timeframe.M5
    assert len(result.analysis.indicators) == 1

    assert result.provenance.input_candle_count == 3
    assert result.provenance.warmup_candle_count == 1
    assert result.provenance.output_candle_count == 2

    assert len(result.provenance.input_fingerprint) == 64


def test_service_calculates_real_indicator_values(
    monkeypatch,
    snapshot,
    spec,
):
    """Tinitiyak na ginagamit ng service ang tunay na calculation engine."""

    monkeypatch.setattr(
        TechnicalAnalysisDataLoader,
        "load",
        Mock(return_value=snapshot),
    )

    service = TechnicalAnalysisService(
        session_factory=Mock(),
    )

    result = service.calculate(
        series_id=1,
        timeframe=Timeframe.M5,
        spec=spec,
    )

    indicator = result.analysis.indicators[0]

    assert indicator.indicator_id == "sma_2"
    assert len(indicator.points) == 2

    assert indicator.points[0].value == pytest.approx(2005.0)
    assert indicator.points[1].value == pytest.approx(2005.0)


def test_service_handles_empty_dataset(
    monkeypatch,
    snapshot,
    spec,
):
    """Tinitiyak na normal na result ang empty historical dataset."""

    empty_snapshot = AnalysisDataSnapshot(
        series=snapshot.series,
        dataset=AnalysisDataset(
            series_id=1,
            timeframe=Timeframe.M5,
            candles=(),
        ),
        warmup_plan=snapshot.warmup_plan,
        warmup_has_more=False,
    )

    monkeypatch.setattr(
        TechnicalAnalysisDataLoader,
        "load",
        Mock(return_value=empty_snapshot),
    )

    service = TechnicalAnalysisService(
        session_factory=Mock(),
    )

    result = service.calculate(
        series_id=1,
        timeframe=Timeframe.M5,
        spec=spec,
    )

    assert result.analysis.availability == AnalysisAvailability.NO_DATA
    assert result.provenance.input_candle_count == 0
    assert result.provenance.output_candle_count == 0


def test_service_does_not_calculate_when_loading_fails(
    monkeypatch,
    spec,
):
    """Tinitiyak na hindi tumatakbo ang engine kapag nabigo ang retrieval."""

    load_mock = Mock(side_effect=RuntimeError("Data retrieval failed."))

    engine_mock = Mock()

    monkeypatch.setattr(
        TechnicalAnalysisDataLoader,
        "load",
        load_mock,
    )

    monkeypatch.setattr(
        TechnicalAnalysisEngine,
        "calculate",
        engine_mock,
    )

    service = TechnicalAnalysisService(
        session_factory=Mock(),
    )

    with pytest.raises(
        RuntimeError,
        match="Data retrieval failed",
    ):
        service.calculate(
            series_id=1,
            timeframe=Timeframe.M5,
            spec=spec,
        )

    engine_mock.assert_not_called()


def test_service_propagates_calculation_failure(
    monkeypatch,
    snapshot,
    spec,
):
    """Tinitiyak na hindi nagtatago ng calculation error ang service."""

    monkeypatch.setattr(
        TechnicalAnalysisDataLoader,
        "load",
        Mock(return_value=snapshot),
    )

    monkeypatch.setattr(
        TechnicalAnalysisEngine,
        "calculate",
        Mock(side_effect=RuntimeError("Calculation failed.")),
    )

    service = TechnicalAnalysisService(
        session_factory=Mock(),
    )

    with pytest.raises(
        RuntimeError,
        match="Calculation failed",
    ):
        service.calculate(
            series_id=1,
            timeframe=Timeframe.M5,
            spec=spec,
        )
