from collections.abc import Sequence
from math import isfinite

from app.technical_analysis.exceptions import InvalidAnalysisInputError


def validate_numeric_inputs(
    values: Sequence[float],
) -> tuple[float, ...]:
    """Sinisigurado na valid at finite ang numerical inputs."""

    result = tuple(values)

    for value in result:
        if not isinstance(value, float) or not isfinite(value):
            raise InvalidAnalysisInputError(
                "Indicator inputs must contain finite float values."
            )

    return result
