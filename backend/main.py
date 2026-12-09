"""FastAPI application entrypoint for AegisSwarm."""

from __future__ import annotations

import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.agents.orchestrator import SwarmOrchestrator
from backend.api.rate_limiter import SlidingWindowRateLimiter
from backend.api.routes import router as api_router
from backend.config import get_settings
from backend.engine.simulator import SimulationEngine


def create_app() -> FastAPI:
    """Create and configure the AegisSwarm FastAPI application instance."""
    settings = get_settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    app = FastAPI(
        title="AegisSwarm API",
        description=(
            "Autonomous Emergency Response & Supply Chain Logistics Swarm "
            "powered by Gemini 2.5 Flash/Pro and deterministic constraint solvers."
        ),
        version="1.0.0",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    engine = SimulationEngine()
    orchestrator = SwarmOrchestrator(engine=engine, settings=settings)

    app.state.engine = engine
    app.state.orchestrator = orchestrator
    app.state.rate_limiter = SlidingWindowRateLimiter(
        max_requests_per_minute=settings.rate_limit_per_minute
    )
    app.state.last_swarm = None

    app.include_router(api_router)
    return app


app = create_app()
