"""FastAPI application entrypoint for AegisSwarm."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.agents.orchestrator import SwarmOrchestrator
from backend.agents.schemas import SwarmCycleResponse
from backend.api.rate_limiter import SlidingWindowRateLimiter
from backend.api.routes import router as api_router
from backend.config import Settings, get_settings
from backend.engine.monitor import AutonomousMonitor, EventBroadcaster
from backend.engine.simulator import SimulationEngine
from backend.engine.weather_provider import WeatherManager


def create_app(settings_override: Settings | None = None) -> FastAPI:
    """Create and configure the AegisSwarm FastAPI application instance."""
    settings = settings_override or get_settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    engine = SimulationEngine()
    orchestrator = SwarmOrchestrator(engine=engine, settings=settings)
    broadcaster = EventBroadcaster()
    weather_manager = WeatherManager(source_mode=settings.weather_source)

    @asynccontextmanager
    async def lifespan(fastapi_app: FastAPI) -> AsyncIterator[None]:
        if settings.weather_source != "simulated":
            weather_manager.refresh_engine_weather(engine)
            fastapi_app.state.monitor.capture_baseline(reset_cooldown=True)
        fastapi_app.state.monitor.start()
        try:
            yield
        finally:
            await fastapi_app.state.monitor.stop()

    app = FastAPI(
        title="AegisSwarm API",
        description=(
            "Autonomous Emergency Response & Supply Chain Logistics Swarm "
            "powered by Gemini and deterministic constraint solvers."
        ),
        version="1.1.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def _on_autonomous_swarm(swarm_res: SwarmCycleResponse) -> None:
        app.state.last_swarm = swarm_res

    monitor = AutonomousMonitor(
        engine=engine,
        orchestrator=orchestrator,
        broadcaster=broadcaster,
        enabled=settings.auto_monitor_enabled,
        interval_seconds=settings.auto_monitor_interval_seconds,
        cooldown_seconds=20.0,
        on_swarm_cycle=_on_autonomous_swarm,
        weather_refresher=weather_manager.refresh_engine_weather,
    )

    app.state.settings = settings
    app.state.engine = engine
    app.state.orchestrator = orchestrator
    app.state.broadcaster = broadcaster
    app.state.monitor = monitor
    app.state.weather_manager = weather_manager
    app.state.rate_limiter = SlidingWindowRateLimiter(
        max_requests_per_minute=settings.rate_limit_per_minute
    )
    app.state.last_swarm = None

    app.include_router(api_router)
    return app


app = create_app()
