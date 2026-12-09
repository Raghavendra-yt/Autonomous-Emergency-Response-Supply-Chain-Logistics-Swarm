"""FastAPI application entrypoint for AegisSwarm."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.agents.orchestrator import SwarmOrchestrator
from backend.agents.schemas import SwarmCycleResponse
from backend.api.middleware import (
    SecurityHeadersAndRequestIDMiddleware,
    configure_logging,
    request_id_ctx,
    resolve_cors_config,
)
from backend.api.rate_limiter import SlidingWindowRateLimiter
from backend.api.routes import router as api_router
from backend.config import Settings, get_settings
from backend.engine.monitor import AutonomousMonitor, EventBroadcaster
from backend.engine.simulator import SimulationEngine
from backend.engine.weather_provider import WeatherManager

logger = logging.getLogger(__name__)
DEFAULT_FRONTEND_DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"


def _mount_frontend_spa(app: FastAPI, dist_dir: Path) -> None:
    """Serve pre-built Vite production assets and SPA index fallback when present."""
    index_file = dist_dir / "index.html"
    if not dist_dir.is_dir() or not index_file.is_file():
        return

    resolved_dist = dist_dir.resolve()
    assets_dir = dist_dir / "assets"
    if assets_dir.is_dir():
        app.mount(
            "/assets",
            StaticFiles(directory=str(assets_dir)),
            name="frontend-assets",
        )

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_frontend_spa(full_path: str) -> FileResponse:
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API endpoint not found.")
        if full_path:
            candidate = (dist_dir / full_path).resolve()
            if candidate.is_relative_to(resolved_dist) and candidate.is_file():
                return FileResponse(candidate)
        return FileResponse(index_file)


def create_app(
    settings_override: Settings | None = None,
    frontend_dist_dir: Path | None = None,
) -> FastAPI:
    """Create and configure the AegisSwarm FastAPI application instance."""
    settings = settings_override or get_settings()
    configure_logging(settings.log_level)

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
        version="1.2.0",
        lifespan=lifespan,
    )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(
        request: Request, exc: Exception
    ) -> JSONResponse:
        req_id = getattr(request.state, "request_id", None) or request_id_ctx.get()
        logger.error(
            "Unhandled server exception (%s)",
            type(exc).__name__,
            extra={"request_id": req_id, "method": request.method, "path": request.url.path},
        )
        return JSONResponse(
            status_code=500,
            content={
                "detail": "Internal server error",
                "error_code": "INTERNAL_ERROR",
                "request_id": req_id,
            },
        )

    allowed_origins, allow_credentials = resolve_cors_config(settings.cors_origins)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=allow_credentials,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "X-Admin-Key", "Authorization", "X-Request-ID"],
    )
    app.add_middleware(SecurityHeadersAndRequestIDMiddleware)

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
    _mount_frontend_spa(app, frontend_dist_dir or DEFAULT_FRONTEND_DIST)
    return app


app = create_app()
