"""Local process na nagpapatakbo ng historical refresh worker."""

import argparse
import logging
import time

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import get_settings
from app.core.database import get_engine, get_session_factory
from app.market_data.adapters.dukascopy import DukascopyProvider
from app.market_data.exceptions import HistoricalDownloaderBusyError
from app.services.historical_execution_coordinator import (
    HistoricalExecutionCoordinator,
)
from app.services.historical_ingestion_service import (
    HistoricalIngestionService,
)
from app.services.historical_refresh_worker import (
    HistoricalRefreshWorker,
)

logger = logging.getLogger(__name__)

LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def verify_local_database() -> None:
    """Sinisiguro na local marketlens database lang ang gagamitin."""

    settings = get_settings()

    # Bawal gumamit ng remote o ibang application database.
    if (
        settings.postgres_host not in LOCAL_HOSTS
        or settings.postgres_db != "marketlens"
    ):
        raise RuntimeError("Historical worker requires the local marketlens database")

    with get_session_factory()() as session:
        # Sinusuri ang aktuwal na database, hindi lang ang .env.
        actual_database = session.scalar(text("SELECT current_database()"))

    if actual_database != "marketlens":
        raise RuntimeError("Connected database is not the marketlens database")


def create_worker() -> HistoricalRefreshWorker:
    """Binubuo ang worker gamit ang existing Phase 4 services."""

    verify_local_database()

    settings = get_settings()
    session_factory = get_session_factory()

    # Ginagamit ulit ang existing Dukascopy provider.
    provider = DukascopyProvider(settings)

    ingestion_service = HistoricalIngestionService(
        session_factory=session_factory,
        provider=provider,
    )

    # Ito ang existing protection laban sa sabay-sabay na execution.
    coordinator = HistoricalExecutionCoordinator(
        engine=get_engine(),
        session_factory=session_factory,
    )

    return HistoricalRefreshWorker(
        session_factory=session_factory,
        ingestion_service=ingestion_service,
        coordinator=coordinator,
    )


def build_parser() -> argparse.ArgumentParser:
    """Tinutukoy ang arguments para sa local worker command."""

    parser = argparse.ArgumentParser(
        description="MarketLens historical refresh worker",
    )

    parser.add_argument(
        "--once",
        action="store_true",
        help="Process at most one pending operation, then exit",
    )

    parser.add_argument(
        "--poll-seconds",
        type=int,
        default=10,
        help="Seconds between pending-operation checks",
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    """Sinisimulan ang worker at pinamamahalaan ang execution loop."""

    args = build_parser().parse_args(argv)

    if not 1 <= args.poll_seconds <= 300:
        raise SystemExit("--poll-seconds must be between 1 and 300")

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    try:
        worker = create_worker()

        logger.info("Historical refresh worker started")

        while True:
            try:
                operation_id = worker.run_once()

                if operation_id is not None:
                    logger.info(
                        "Historical operation %s execution returned",
                        operation_id,
                    )

            except HistoricalDownloaderBusyError:
                # May ibang downloader na may hawak ng global lock.
                logger.info("Another downloader is active; execution deferred")

            if args.once:
                break

            # May pagitan ang polling para hindi ma-overload ang DB.
            time.sleep(args.poll_seconds)

    except KeyboardInterrupt:
        logger.info("Historical refresh worker stopped by user")
        return 0

    except (SQLAlchemyError, RuntimeError, Exception):
        # Humihinto sa unexpected failure para maiwasan ang retry storm.
        logger.exception("Historical refresh worker stopped unexpectedly")
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
