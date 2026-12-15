from dataclasses import replace
from datetime import timedelta

from app.market_data.historical_ingestion_contracts import (
    HistoricalIngestionRequest,
    HistoricalWindowPlan,
)


class HistoricalWindowPlanner:
    """Divide historical requests into bounded and contiguous windows."""

    @staticmethod
    def plan(
        request: HistoricalIngestionRequest,
    ) -> list[HistoricalWindowPlan]:
        """Generate an ordered window plan for the requested interval."""

        # Require the existing validated historical request contract.
        if not isinstance(request, HistoricalIngestionRequest):
            raise TypeError("Historical ingestion request is required")

        market_request = request.market_request
        requested_end = market_request.end_time

        window_duration = timedelta(days=request.window_days)

        current_start = market_request.start_time

        plans: list[HistoricalWindowPlan] = []

        # Continue until the complete historical interval is planned.
        while current_start < requested_end:
            remaining_duration = requested_end - current_start

            # Shorten the final window when necessary.
            current_end = current_start + min(
                window_duration,
                remaining_duration,
            )

            # Preserve financial identity while replacing time boundaries.
            window_request = replace(
                market_request,
                start_time=current_start,
                end_time=current_end,
            )

            # Construct a validated and sequential historical window.
            plan = HistoricalWindowPlan(
                window_number=len(plans) + 1,
                market_request=window_request,
            )

            plans.append(plan)

            # Start the next interval exactly where this interval ends.
            current_start = current_end

        return plans
