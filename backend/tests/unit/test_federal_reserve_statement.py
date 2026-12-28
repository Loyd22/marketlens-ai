"""Unit tests para sa FOMC statement at policy rate normalization."""

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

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
from app.economic_context.federal_reserve_statement import (
    _parse_rate_value,
    extract_federal_funds_target_range,
    parse_fomc_statement,
)
from app.economic_context.http_transport import (
    EconomicHttpResponse,
)

MEETING_DATE = date(2027, 3, 17)

STATEMENT_URL = (
    "https://www.federalreserve.gov/newsevents/pressreleases/monetary20270317a.htm"
)

MAINTAIN_DECISION = (
    "The Committee decided to maintain the target range "
    "for the federal funds rate at 4 to 4-1/4 percent."
)


def _statement_html(
    decision: str = MAINTAIN_DECISION,
    release_time: str = ("For release at 2:00 p.m. EDT"),
    publication_date: str = "March 17, 2027",
    extra: str = "",
) -> str:
    """Gumagawa ng synthetic FOMC statement document."""

    return f"""
    <html>
        <head>
            <title>
                Federal Reserve issues FOMC statement
            </title>
        </head>
        <body>
            <p>{publication_date}</p>

            <h3>
                Federal Reserve issues FOMC statement
            </h3>

            <p>{release_time}</p>

            <p>
                The Committee seeks to achieve
                price stability.
            </p>

            <p>{decision}</p>

            <p>{extra}</p>

            <p>
                Voting for the monetary policy action
                were committee members.
            </p>

            <p>
                For media inquiries, contact the
                Federal Reserve.
            </p>
        </body>
    </html>
    """


def _response(
    html: str,
    *,
    url: str = STATEMENT_URL,
    retrieved_at: datetime | None = None,
) -> EconomicHttpResponse:
    """Gumagawa ng mocked official Federal Reserve response."""

    return EconomicHttpResponse(
        source_url=url,
        retrieved_at=(
            retrieved_at
            or datetime(
                2027,
                3,
                18,
                tzinfo=timezone.utc,
            )
        ),
        status_code=200,
        media_type="text/html",
        body=html.encode("utf-8"),
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("0", Decimal("0")),
        ("4", Decimal("4")),
        ("4.25", Decimal("4.25")),
        ("1/4", Decimal("0.25")),
        ("1/2", Decimal("0.5")),
        ("3/4", Decimal("0.75")),
        ("3-1/2", Decimal("3.5")),
        ("4-3/4", Decimal("4.75")),
        ("3‑3/4", Decimal("3.75")),
        ("4½", Decimal("4.5")),
        ("¼", Decimal("0.25")),
        ("4 1/4", Decimal("4.25")),
    ],
)
def test_exact_rate_conversion(
    raw: str,
    expected: Decimal,
) -> None:
    """Sinusuri ang exact conversion ng mixed fractions."""

    assert _parse_rate_value(raw) == expected


@pytest.mark.parametrize(
    "invalid_value",
    [
        "unknown",
        "1/0",
        "1/3",
        "NaN",
        "Infinity",
        "4-5/4",
    ],
)
def test_invalid_rate_values(
    invalid_value: str,
) -> None:
    """Hindi tinatanggap ang malformed o unsupported rates."""

    with pytest.raises(ValueError):
        _parse_rate_value(invalid_value)


@pytest.mark.parametrize(
    ("decision", "expected_lower", "expected_upper"),
    [
        (
            "The Committee decided to maintain the target range "
            "for the federal funds rate at 4 to 4-1/4 percent.",
            Decimal("4"),
            Decimal("4.25"),
        ),
        (
            "The Committee decided to lower the target range "
            "for the federal funds rate by 1/4 percentage point "
            "to 3-1/2 to 3-3/4 percent.",
            Decimal("3.5"),
            Decimal("3.75"),
        ),
        (
            "The Committee decided to raise the target range "
            "for the federal funds rate by 1/2 percentage point "
            "to 4-3/4 to 5 percent.",
            Decimal("4.75"),
            Decimal("5"),
        ),
        (
            "The Committee decided to raise the target range "
            "for the federal funds rate to 1/4 to 1/2 percent.",
            Decimal("0.25"),
            Decimal("0.5"),
        ),
    ],
)
def test_official_decision_extraction(
    decision: str,
    expected_lower: Decimal,
    expected_upper: Decimal,
) -> None:
    """Sinusuri ang maintenance, increase, at decrease decisions."""

    result = extract_federal_funds_target_range(decision)

    assert result.lower == expected_lower
    assert result.upper == expected_upper


def test_dissenting_rate_proposal_is_ignored() -> None:
    """Hindi ginagamit ang alternative rate ng dissenting member."""

    statement = (
        MAINTAIN_DECISION + " Voting against this action was a member "
        "who preferred a target range of "
        "3-3/4 to 4 percent."
    )

    result = extract_federal_funds_target_range(statement)

    assert result.lower == Decimal("4")
    assert result.upper == Decimal("4.25")


def test_lower_bound_must_be_below_upper_bound() -> None:
    """Hindi tinatanggap ang reversed interest rate bounds."""

    statement = (
        "The Committee decided to maintain the target range "
        "for the federal funds rate at 5 to 4 percent."
    )

    with pytest.raises(ValueError):
        extract_federal_funds_target_range(statement)


def test_conflicting_official_ranges_are_rejected() -> None:
    """Hindi pumipili sa dalawang conflicting official ranges."""

    statement = (
        MAINTAIN_DECISION + " The Committee decided to maintain the target range "
        "for the federal funds rate at 5 to 5-1/4 percent."
    )

    with pytest.raises(ValueError):
        extract_federal_funds_target_range(statement)


def test_statement_normalization() -> None:
    """Sinusuri ang released events at actual rate observations."""

    result = parse_fomc_statement(
        _response(_statement_html()),
        MEETING_DATE,
    )

    assert len(result.events) == 2

    assert len(result.observations) == 2

    assert result.rejected_count == 0

    assert not result.warnings

    assert {record.data.event_type for record in result.events} == {
        EconomicEventType.FOMC_STATEMENT,
        EconomicEventType.FED_RATE_DECISION,
    }

    assert all(
        record.data.status == EconomicEventStatus.RELEASED for record in result.events
    )


def test_rate_observations() -> None:
    """Sinusuri ang indicator, unit, at actual policy rate bounds."""

    result = parse_fomc_statement(
        _response(_statement_html()),
        MEETING_DATE,
    )

    values = {
        record.data.indicator: record.data.value for record in result.observations
    }

    assert values == {
        EconomicIndicator.FED_RATE_LOWER: Decimal("4"),
        EconomicIndicator.FED_RATE_UPPER: Decimal("4.25"),
    }

    for record in result.observations:
        observation = record.data

        assert observation.event_key == "us:fed_rate_decision:2027-03-17"

        assert observation.value_type == EconomicValueType.ACTUAL

        assert observation.reference_period is None

        assert observation.unit.value == "percent"


def test_publication_timezone_conversion() -> None:
    """Sinusuri ang official Eastern publication time sa UTC."""

    result = parse_fomc_statement(
        _response(_statement_html()),
        MEETING_DATE,
    )

    for record in result.events:
        provenance = record.data.provenance

        assert provenance.published_at.value == datetime(
            2027,
            3,
            17,
            18,
            0,
            tzinfo=timezone.utc,
        )

        assert provenance.published_at.precision == TimestampPrecision.MINUTE

        assert provenance.external_id == "monetary20270317a"

        assert provenance.source_url == STATEMENT_URL

        assert record.data.released_at.value is None


def test_date_only_publication() -> None:
    """Pinapanatili ang date-only precision kung walang exact time."""

    result = parse_fomc_statement(
        _response(_statement_html(release_time="For immediate release")),
        MEETING_DATE,
    )

    assert result.events[0].data.provenance.published_at.value == MEETING_DATE

    assert (
        result.events[0].data.provenance.published_at.precision
        == TimestampPrecision.DATE_ONLY
    )


def test_wrong_timezone_label_is_rejected() -> None:
    """Hindi tinatanggap ang timezone na salungat sa release date."""

    with pytest.raises(InvalidEconomicProviderResponseError):
        parse_fomc_statement(
            _response(_statement_html(release_time=("For release at 2:00 p.m. EST"))),
            MEETING_DATE,
        )


def test_future_publication_timestamp_is_rejected() -> None:
    """Hindi tinatanggap ang publication na nasa future pa."""

    with pytest.raises(InvalidEconomicProviderResponseError):
        parse_fomc_statement(
            _response(
                _statement_html(),
                retrieved_at=datetime(
                    2027,
                    3,
                    17,
                    17,
                    tzinfo=timezone.utc,
                ),
            ),
            MEETING_DATE,
        )


def test_mismatched_statement_document_date() -> None:
    """Dapat tugma ang document date sa expected meeting date."""

    with pytest.raises(InvalidEconomicProviderResponseError):
        parse_fomc_statement(
            _response(_statement_html(publication_date="March 18, 2027")),
            MEETING_DATE,
        )


def test_mismatched_statement_url_date() -> None:
    """Hindi tinatanggap ang statement URL ng ibang meeting."""

    with pytest.raises(InvalidEconomicProviderResponseError):
        parse_fomc_statement(
            _response(
                _statement_html(),
                url=STATEMENT_URL.replace(
                    "20270317",
                    "20270318",
                ),
            ),
            MEETING_DATE,
        )


def test_unapproved_statement_source() -> None:
    """Hindi tinatanggap ang unofficial statement host."""

    with pytest.raises(InvalidEconomicProviderResponseError):
        parse_fomc_statement(
            _response(
                _statement_html(),
                url=STATEMENT_URL.replace(
                    "www.federalreserve.gov",
                    "example.com",
                ),
            ),
            MEETING_DATE,
        )


def test_missing_range_preserves_statement_evidence() -> None:
    """Sine-save ang statement evidence kahit unavailable ang rate."""

    result = parse_fomc_statement(
        _response(
            _statement_html(decision=("The Committee discussed monetary policy."))
        ),
        MEETING_DATE,
    )

    assert len(result.events) == 1

    assert result.events[0].data.event_type == EconomicEventType.FOMC_STATEMENT

    assert not result.observations

    assert result.rejected_count == 2

    assert result.warnings


def test_version_keys_ignore_retrieval_time() -> None:
    """Hindi gumagawa ng duplicate versions sa identical refresh."""

    first = parse_fomc_statement(
        _response(_statement_html()),
        MEETING_DATE,
    )

    second = parse_fomc_statement(
        _response(
            _statement_html(),
            retrieved_at=datetime(
                2027,
                3,
                20,
                tzinfo=timezone.utc,
            ),
        ),
        MEETING_DATE,
    )

    assert [record.version_key for record in first.events] == [
        record.version_key for record in second.events
    ]

    assert [record.version_key for record in first.observations] == [
        record.version_key for record in second.observations
    ]


def test_rate_change_produces_new_version() -> None:
    """Nagbabago ang observation fingerprint kapag nagbago ang rate."""

    first = parse_fomc_statement(
        _response(_statement_html()),
        MEETING_DATE,
    )

    second = parse_fomc_statement(
        _response(
            _statement_html(
                decision=(
                    "The Committee decided to maintain "
                    "the target range for the federal funds "
                    "rate at 4-1/4 to 4-1/2 percent."
                )
            )
        ),
        MEETING_DATE,
    )

    assert first.observations[0].data.event_key == second.observations[0].data.event_key

    assert first.observations[0].version_key != second.observations[0].version_key


def test_statement_text_change_produces_new_version() -> None:
    """Nade-detect ang changed statement kahit pareho ang policy rates."""

    first = parse_fomc_statement(
        _response(_statement_html()),
        MEETING_DATE,
    )

    second = parse_fomc_statement(
        _response(_statement_html(extra="Additional policy context.")),
        MEETING_DATE,
    )

    assert first.events[0].version_key != second.events[0].version_key

    assert first.observations[0].version_key == second.observations[0].version_key
