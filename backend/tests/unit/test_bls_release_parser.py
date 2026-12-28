"""Unit tests para sa BLS release normalization."""

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from app.economic_context.bls_release_parser import (
    parse_bls_release,
)
from app.economic_context.contracts import (
    EconomicEventStatus,
    EconomicEventType,
    EconomicIndicator,
    EconomicValueType,
    TimestampPrecision,
)
from app.economic_context.exceptions import (
    InvalidEconomicProviderResponseError,
)
from app.economic_context.http_transport import (
    EconomicHttpResponse,
)

CPI_HTML = """
<html>
<body>

<pre>
Transmission of material in this release is embargoed until
8:30 a.m. (ET) Wednesday, March 17, 2027
USDL-27-1234

CONSUMER PRICE INDEX - FEBRUARY 2027
</pre>

<table>
    <tr>
        <th></th>
        <th colspan="3">
            Seasonally adjusted changes from preceding month
        </th>
        <th rowspan="2">
            Un-adjusted 12-mos. ended Feb. 2027
        </th>
    </tr>
    <tr>
        <th></th>
        <th>Dec. 2026</th>
        <th>Jan. 2027</th>
        <th>Feb. 2027</th>
    </tr>
    <tr>
        <th>All items</th>
        <td>0.1</td>
        <td>0.2</td>
        <td>0.3</td>
        <td>3.2</td>
    </tr>
    <tr>
        <th>All items less food and energy</th>
        <td>0.2</td>
        <td>0.3</td>
        <td>0.4</td>
        <td>3.5</td>
    </tr>
</table>

</body>
</html>
"""


NFP_HTML = """
<html>
<body>

<pre>
Transmission of material in this news release is embargoed until
USDL-27-5678
8:30 a.m. (ET) Friday, March 5, 2027

THE EMPLOYMENT SITUATION - FEBRUARY 2027
</pre>

<table>
    <tr>
        <th>Category</th>
        <th>Feb. 2026</th>
        <th>Dec. 2026</th>
        <th>Jan. 2027(p)</th>
        <th>Feb. 2027(p)</th>
    </tr>
    <tr>
        <th colspan="5">
            EMPLOYMENT BY SELECTED INDUSTRY
            (Over-the-month change, in thousands)
        </th>
    </tr>
    <tr>
        <th>Total nonfarm</th>
        <td>120</td>
        <td>130</td>
        <td>145</td>
        <td>-25</td>
    </tr>
</table>

</body>
</html>
"""


def _response(
    html: str,
    retrieved_day: int = 20,
) -> EconomicHttpResponse:
    """Gumagawa ng synthetic official-release response."""

    return EconomicHttpResponse(
        source_url=("https://www.bls.gov/news.release/archives/fixture.htm"),
        retrieved_at=datetime(
            2027,
            3,
            retrieved_day,
            tzinfo=timezone.utc,
        ),
        status_code=200,
        media_type="text/html",
        body=html.encode("utf-8"),
    )


def test_cpi_release_metadata() -> None:
    """Sinusuri ang CPI event at publication metadata."""

    result = parse_bls_release(
        _response(CPI_HTML),
        EconomicEventType.CPI_RELEASE,
    )

    event = result.event.data

    assert event.event_key == "us:cpi_release:2027-02"

    assert event.reference_period == date(2027, 2, 1)

    assert event.status == EconomicEventStatus.RELEASED

    assert event.provenance.external_id == "USDL-27-1234"

    assert event.provenance.published_at.value == datetime(
        2027,
        3,
        17,
        12,
        30,
        tzinfo=timezone.utc,
    )

    assert event.provenance.published_at.precision == TimestampPrecision.MINUTE

    assert event.scheduled_at.value is None
    assert event.released_at.value is None


def test_cpi_actual_values() -> None:
    """Sinusuri ang apat na supported CPI actual indicators."""

    result = parse_bls_release(
        _response(CPI_HTML),
        EconomicEventType.CPI_RELEASE,
    )

    actual_values = {
        record.data.indicator: record.data.value
        for record in result.observations
        if (record.data.value_type == EconomicValueType.ACTUAL)
    }

    assert actual_values == {
        EconomicIndicator.CPI_MOM: Decimal("0.3"),
        EconomicIndicator.CPI_YOY: Decimal("3.2"),
        EconomicIndicator.CORE_CPI_MOM: Decimal("0.4"),
        EconomicIndicator.CORE_CPI_YOY: Decimal("3.5"),
    }

    assert result.rejected_count == 0
    assert not result.warnings


def test_cpi_previous_values() -> None:
    """Sinusuri ang previous-month CPI observations."""

    result = parse_bls_release(
        _response(CPI_HTML),
        EconomicEventType.CPI_RELEASE,
    )

    previous = {
        record.data.indicator: record.data.value
        for record in result.observations
        if (record.data.value_type == EconomicValueType.PREVIOUS)
    }

    assert previous == {
        EconomicIndicator.CPI_MOM: Decimal("0.2"),
        EconomicIndicator.CORE_CPI_MOM: Decimal("0.3"),
    }

    for record in result.observations:
        if record.data.value_type == EconomicValueType.PREVIOUS:
            assert record.data.reference_period == date(2027, 1, 1)


def test_missing_cpi_value_is_not_zero() -> None:
    """Hindi ginagawang zero ang unavailable annual data."""

    html = CPI_HTML.replace(
        "<td>3.2</td>",
        "<td>-</td>",
    )

    result = parse_bls_release(
        _response(html),
        EconomicEventType.CPI_RELEASE,
    )

    assert result.rejected_count == 1
    assert result.warnings

    assert not any(
        record.data.indicator == EconomicIndicator.CPI_YOY
        for record in result.observations
    )


def test_actual_zero_is_preserved() -> None:
    """Tinatanggap ang tunay na zero economic observation."""

    html = CPI_HTML.replace(
        "<td>3.2</td>",
        "<td>0.0</td>",
    )

    result = parse_bls_release(
        _response(html),
        EconomicEventType.CPI_RELEASE,
    )

    annual = next(
        record.data
        for record in result.observations
        if record.data.indicator == EconomicIndicator.CPI_YOY
    )

    assert annual.value == Decimal("0.0")
    assert result.rejected_count == 0


def test_nfp_actual_is_converted_to_jobs() -> None:
    """Kino-convert ang thousands sa signed whole jobs."""

    result = parse_bls_release(
        _response(NFP_HTML),
        EconomicEventType.NFP_RELEASE,
    )

    actual = next(
        record.data
        for record in result.observations
        if record.data.value_type == EconomicValueType.ACTUAL
    )

    assert actual.indicator == EconomicIndicator.NFP_CHANGE
    assert actual.value == Decimal("-25000")
    assert actual.reference_period == date(2027, 2, 1)

    assert result.rejected_count == 0


def test_nfp_previous_periods() -> None:
    """Pinapanatili ang dalawang previous reference periods."""

    result = parse_bls_release(
        _response(NFP_HTML),
        EconomicEventType.NFP_RELEASE,
    )

    previous = {
        record.data.reference_period: record.data.value
        for record in result.observations
        if record.data.value_type == EconomicValueType.PREVIOUS
    }

    assert previous == {
        date(2027, 1, 1): Decimal("145000"),
        date(2026, 12, 1): Decimal("130000"),
    }

    assert all(
        record.data.event_key == "us:nfp_release:2027-02"
        for record in result.observations
    )


def test_no_forecast_is_fabricated() -> None:
    """Hindi gumagawa ng forecast mula sa actual data."""

    result = parse_bls_release(
        _response(CPI_HTML),
        EconomicEventType.CPI_RELEASE,
    )

    assert not any(
        record.data.value_type == EconomicValueType.FORECAST
        for record in result.observations
    )


def test_version_key_ignores_retrieval_time() -> None:
    """Hindi nagbabago ang version sa identical refresh."""

    first = parse_bls_release(
        _response(CPI_HTML, retrieved_day=20),
        EconomicEventType.CPI_RELEASE,
    )

    second = parse_bls_release(
        _response(CPI_HTML, retrieved_day=21),
        EconomicEventType.CPI_RELEASE,
    )

    assert first.event.version_key == second.event.version_key

    assert [record.version_key for record in first.observations] == [
        record.version_key for record in second.observations
    ]


def test_changed_value_generates_new_version() -> None:
    """Gumagawa ng bagong fingerprint kapag nagbago ang value."""

    original = parse_bls_release(
        _response(CPI_HTML),
        EconomicEventType.CPI_RELEASE,
    )

    changed = parse_bls_release(
        _response(
            CPI_HTML.replace(
                "<td>3.2</td>",
                "<td>3.4</td>",
            )
        ),
        EconomicEventType.CPI_RELEASE,
    )

    original_annual = next(
        record
        for record in original.observations
        if record.data.indicator == EconomicIndicator.CPI_YOY
    )

    changed_annual = next(
        record
        for record in changed.observations
        if record.data.indicator == EconomicIndicator.CPI_YOY
    )

    assert original.event.data.event_key == changed.event.data.event_key

    assert original_annual.version_key != changed_annual.version_key


def test_future_publication_time_is_rejected() -> None:
    """Hindi tinatanggap ang release timestamp na nasa future."""

    with pytest.raises(InvalidEconomicProviderResponseError):
        parse_bls_release(
            _response(CPI_HTML, retrieved_day=10),
            EconomicEventType.CPI_RELEASE,
        )


def test_missing_release_metadata_is_rejected() -> None:
    """Dapat mag-fail kapag walang official publication evidence."""

    html = CPI_HTML.replace(
        "USDL-27-1234",
        "",
    )

    with pytest.raises(InvalidEconomicProviderResponseError):
        parse_bls_release(
            _response(html),
            EconomicEventType.CPI_RELEASE,
        )


def test_wrong_annual_reference_month_is_rejected() -> None:
    """Hindi kinukuha ang CPI value mula sa maling annual column."""

    html = CPI_HTML.replace(
        "ended Feb. 2027",
        "ended Jan. 2027",
    )

    with pytest.raises(InvalidEconomicProviderResponseError):
        parse_bls_release(
            _response(html),
            EconomicEventType.CPI_RELEASE,
        )


def test_invalid_numeric_value_is_not_fabricated() -> None:
    """Iniiwasan ang invalid o fabricated numerical values."""

    html = CPI_HTML.replace(
        "<td>3.2</td>",
        "<td>unknown</td>",
    )

    result = parse_bls_release(
        _response(html),
        EconomicEventType.CPI_RELEASE,
    )

    assert result.rejected_count == 1
    assert result.warnings


def test_invalid_table_structure_is_rejected() -> None:
    """Hindi nagpo-produce ng observations mula sa maling table."""

    html = NFP_HTML.replace(
        "Over-the-month change, in thousands",
        "Total employment levels",
    )

    with pytest.raises(InvalidEconomicProviderResponseError):
        parse_bls_release(
            _response(html),
            EconomicEventType.NFP_RELEASE,
        )
