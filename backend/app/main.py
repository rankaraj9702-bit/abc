"""FastAPI application entrypoint with safe lifecycle management."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import router
from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.core.orchestrator import TradingOrchestrator
from app.database.session import init_db

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(settings.log_level)
    await init_db(settings.database_url)
    orchestrator = TradingOrchestrator(settings)
    await orchestrator.load_persisted_configurations()
    await orchestrator.bootstrap_live_connection()
    # Seed initial snapshot so dashboard immediately displays evaluated universe in PAPER mode
    await orchestrator.step_cycle()
    orchestrator.start_market_feed_loop()
    app.state.orchestrator = orchestrator
    logger.info("Application initialized", mode=orchestrator.mode.value)
    try:
        yield
    finally:
        await orchestrator.stop_engine()
        await orchestrator.stop_market_feed_loop()
        orchestrator.stop_kite_streaming()
        logger.info("Application shutdown complete")


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="1.0.0",
        description="Cost-aware, high-liquidity intraday algorithmic trading platform for NSE via Zerodha Kite Connect",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(router)
    return app


app = create_app()
