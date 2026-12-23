"""FastAPI application entry point for MarketLens AI."""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.health_routes import router as health_router
from app.api.historical_operation_routes import (
    router as historical_operation_router,
)
from app.api.market_data_routes import router as market_data_router
from app.api.technical_analysis_routes import (
    router as technical_analysis_router,
)
from app.core.config import get_settings

settings = get_settings()

app = FastAPI(
    title="MarketLens AI API",
    description="Gold (XAU/USD) research and decision-support API",
    version="0.1.0",
)

# Allow the configured local dashboard to access read-only API endpoints.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.backend_cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)

# Register existing APIs and the new ingestion status endpoint.
app.include_router(health_router)
app.include_router(market_data_router)
app.include_router(historical_operation_router)
# I-register ang technical analysis API endpoints.
app.include_router(technical_analysis_router)
