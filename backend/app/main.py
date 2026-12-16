"""FastAPI application entry point for MarketLens AI."""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.health_routes import router as health_router
from app.api.market_data_routes import router as market_data_router
from app.core.config import get_settings

settings = get_settings()

app = FastAPI(
    title="MarketLens AI API",
    description="Gold (XAU/USD) research and decision-support API",
    version="0.1.0",
)

# Permit the local React frontend to call read-only backend endpoints.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.backend_cors_origins,
    allow_credentials=False,
    allow_methods=["GET"],
    allow_headers=["Content-Type"],
)

# Keep existing health endpoints and register the market-data API.
app.include_router(health_router)
app.include_router(market_data_router)
