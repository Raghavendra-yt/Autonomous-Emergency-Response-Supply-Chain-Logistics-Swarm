"""FastAPI REST & SSE endpoints for AegisSwarm simulation, swarm dispatch, and HITL controls."""

from __future__ import annotations

import asyncio
import json
import secrets
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.agents.orchestrator import SwarmOrchestrator
from backend.agents.schemas import SwarmCycleResponse
from backend.api.rate_limiter import SlidingWindowRateLimiter
from backend.config import Settings, get_settings
from backend.engine.models import (
    DispatchOrder,
    DisruptionType,
    ProcurementOrder,
    Supplier,
    WorldSnapshot,
)
from backend.engine.monitor import AutonomousMonitor, EventBroadcaster
from backend.engine.simulator import SimulationEngine

router = APIRouter(prefix="/api", tags=["AegisSwarm"])


def _enforce_rate_limit(request: Request) -> None:
    limiter: SlidingWindowRateLimiter | None = getattr(
        request.app.state, "rate_limiter", None
    )
    if limiter is None:
        return
    client_ip = request.client.host if request.client else "unknown"
    allowed, retry_after = limiter.allow(client_ip)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail=(
                f"Rate limit exceeded: max {limiter.max_requests} swarm/disruption requests "
                f"per minute. Retry in {retry_after}s."
            ),
            headers={"Retry-After": str(retry_after)},
        )


def _require_admin_key(request: Request) -> None:
    """Enforce optional ADMIN_API_KEY on mutating endpoints when configured."""
    settings = _get_settings_from_request(request)
    expected = (settings.admin_api_key or "").strip()
    if not expected:
        return
    provided = request.headers.get("X-Admin-Key", "").strip()
    if not provided:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.lower().startswith("bearer "):
            provided = auth_header[7:].strip()
    if not provided or not secrets.compare_digest(provided, expected):
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing admin API key.",
        )


DispatchIdPath = Annotated[
    str,
    Path(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9_-]+$"),
]


class ReadinessStatus(BaseModel):
    """Structured readiness probe fields exposed by /api/health."""

    weather_source: str
    gemini_configured: bool
    monitor_running: bool
    suppliers_count: int


class HealthResponse(BaseModel):
    """System health, readiness probe, and model configuration summary."""

    status: str
    service: str
    gemini_configured: bool
    flash_model: str
    pro_model: str
    active_disruption: str | None
    weather_source: str = "SIMULATED"
    monitor_running: bool = False
    monitor_enabled: bool = True
    suppliers_count: int = 0
    readiness: ReadinessStatus


class MetricsResponse(BaseModel):
    """Runtime execution and latency metrics exposed by /api/metrics."""

    swarm_cycles: int
    autonomous_cycles: int
    fallbacks: int
    fallback_agent_steps: int
    cache_hits: int
    avg_latency_ms: float


class StateResponse(BaseModel):
    """Current world snapshot, latest swarm trace, and monitor status."""

    snapshot: WorldSnapshot
    last_swarm: SwarmCycleResponse | None = None
    monitor: dict[str, Any] | None = None


class DispatchRequest(BaseModel):
    """Optional request body for manual swarm dispatch execution."""

    model_config = ConfigDict(extra="forbid")

    trigger_reason: str = Field(
        default="Manual Swarm Dispatch Cycle",
        min_length=1,
        max_length=200,
    )
    force_fallback: bool = Field(default=False)

    @field_validator("trigger_reason")
    @classmethod
    def _strip_trigger_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("trigger_reason cannot be empty or whitespace")
        return cleaned


class DisruptionRequest(BaseModel):
    """Request payload for triggering one of the 3 emergency scenarios."""

    model_config = ConfigDict(extra="forbid")

    disruption_type: DisruptionType
    force_fallback: bool = Field(default=False)
    trigger_swarm: bool = Field(default=True)


class DisruptionResponse(SwarmCycleResponse):
    """Response combining disruption mutation summary and triggered swarm cycle."""

    disruption_event: dict[str, Any]


class TickRequest(BaseModel):
    """Optional payload for advancing vehicle telemetry positions."""

    model_config = ConfigDict(extra="forbid")

    step_pct: float = Field(default=10.0, ge=1.0, le=50.0)


class DispatchActionResponse(BaseModel):
    """Response after approving, overriding, or rejecting a dispatch order."""

    dispatch: DispatchOrder
    snapshot: WorldSnapshot


class MonitorToggleRequest(BaseModel):
    """Optional request body to explicitly set or toggle Auto-Monitor."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None


def _get_engine(request: Request) -> SimulationEngine:
    return request.app.state.engine


def _get_orchestrator(request: Request) -> SwarmOrchestrator:
    return request.app.state.orchestrator


def _get_monitor(request: Request) -> AutonomousMonitor:
    return request.app.state.monitor


def _get_broadcaster(request: Request) -> EventBroadcaster:
    return request.app.state.broadcaster


def _get_settings_from_request(request: Request) -> Settings:
    return getattr(request.app.state, "settings", None) or get_settings()


@router.get("/health", response_model=HealthResponse)
def health_check(request: Request) -> HealthResponse:
    """Return API health, readiness block, Gemini status, and monitor status."""
    settings = _get_settings_from_request(request)
    engine = _get_engine(request)
    monitor = _get_monitor(request)
    snap = engine.get_snapshot()
    mon_status = monitor.get_status()
    weather_mgr = getattr(request.app.state, "weather_manager", None)
    active_weather_source = (
        snap.weather.source
        if snap.active_disruption is not None
        else (weather_mgr.active_source if weather_mgr is not None else snap.weather.source)
    )
    monitor_running = bool(mon_status["running"])
    suppliers_count = len(snap.suppliers)
    return HealthResponse(
        status="healthy",
        service="AegisSwarm Emergency Response & Logistics Swarm",
        gemini_configured=settings.gemini_enabled,
        flash_model=settings.gemini_flash_model,
        pro_model=settings.gemini_pro_model,
        active_disruption=snap.active_disruption,
        weather_source=active_weather_source,
        monitor_running=monitor_running,
        monitor_enabled=bool(mon_status["enabled"]),
        suppliers_count=suppliers_count,
        readiness=ReadinessStatus(
            weather_source=active_weather_source,
            gemini_configured=settings.gemini_enabled,
            monitor_running=monitor_running,
            suppliers_count=suppliers_count,
        ),
    )


@router.get("/metrics", response_model=MetricsResponse)
def get_metrics(request: Request) -> MetricsResponse:
    """Return operational counters for swarm cycles, fallbacks, cache hits, and avg latency."""
    orchestrator = _get_orchestrator(request)
    monitor = _get_monitor(request)
    orch_metrics = orchestrator.get_metrics()
    return MetricsResponse(
        swarm_cycles=int(orch_metrics["swarm_cycles"]),
        autonomous_cycles=int(monitor.total_autonomous_cycles),
        fallbacks=int(orch_metrics["fallbacks"]),
        fallback_agent_steps=int(orch_metrics["fallback_agent_steps"]),
        cache_hits=int(orch_metrics["cache_hits"]),
        avg_latency_ms=float(orch_metrics["avg_latency_ms"]),
    )


@router.get("/state", response_model=StateResponse)
def get_world_state(request: Request) -> StateResponse:
    """Return full simulation snapshot, most recent 5-agent trace, and monitor status."""
    engine = _get_engine(request)
    monitor = _get_monitor(request)
    return StateResponse(
        snapshot=engine.get_snapshot(),
        last_swarm=request.app.state.last_swarm,
        monitor=monitor.get_status(),
    )


@router.get("/suppliers", response_model=list[Supplier])
def list_suppliers(request: Request) -> list[Supplier]:
    """Return all regional Telangana suppliers and live catalogue stock."""
    return _get_engine(request).get_snapshot().suppliers


@router.get("/procurement", response_model=list[ProcurementOrder])
def list_procurement_orders(request: Request) -> list[ProcurementOrder]:
    """Return placed, in-transit, and received supplier procurement orders."""
    return _get_engine(request).get_snapshot().procurement_orders


@router.get("/monitor/status")
def get_monitor_status(request: Request) -> dict[str, Any]:
    """Return live AutonomousMonitor status, last check time, and recent autonomous triggers."""
    return _get_monitor(request).get_status()


@router.post("/monitor/toggle", dependencies=[Depends(_require_admin_key)])
def toggle_monitor(
    request: Request,
    payload: MonitorToggleRequest | None = None,
) -> dict[str, Any]:
    """Enable, disable, or toggle the AutonomousMonitor trigger loop."""
    req = payload or MonitorToggleRequest()
    return _get_monitor(request).set_enabled(req.enabled)


@router.get("/events/stream")
async def stream_events(request: Request, once: bool = False) -> StreamingResponse:
    """Stream real-time world snapshots and swarm cycles over Server-Sent Events (SSE)."""
    broadcaster = _get_broadcaster(request)
    engine = _get_engine(request)
    monitor = _get_monitor(request)
    queue = await broadcaster.subscribe()

    async def event_generator() -> AsyncIterator[str]:
        try:
            initial_payload = {
                "snapshot": engine.get_snapshot().model_dump(),
                "last_swarm": (
                    request.app.state.last_swarm.model_dump()
                    if request.app.state.last_swarm is not None
                    else None
                ),
                "monitor": monitor.get_status(),
            }
            yield f"event: snapshot\ndata: {json.dumps(initial_payload)}\n\n"
            if once:
                return
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield f"event: {msg['event']}\ndata: {json.dumps(msg['data'])}\n\n"
                except TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            await broadcaster.unsubscribe(queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/swarm/dispatch", response_model=SwarmCycleResponse)
def run_swarm_dispatch(
    request: Request,
    payload: DispatchRequest | None = None,
) -> SwarmCycleResponse:
    """Execute the 5-agent swarm pipeline and dispatch/reroute relief fleet."""
    _enforce_rate_limit(request)
    req = payload or DispatchRequest()
    orchestrator = _get_orchestrator(request)
    monitor = _get_monitor(request)
    broadcaster = _get_broadcaster(request)

    result = orchestrator.run_swarm_cycle(
        trigger_reason=req.trigger_reason,
        force_fallback=req.force_fallback,
    )
    request.app.state.last_swarm = result
    monitor.capture_baseline(reset_cooldown=False)
    broadcaster.publish(
        "swarm",
        {"swarm": result.model_dump(), "monitor": monitor.get_status()},
    )
    return result


@router.post(
    "/simulate/disruption",
    response_model=DisruptionResponse,
    dependencies=[Depends(_require_admin_key)],
)
def simulate_disruption(
    request: Request,
    payload: DisruptionRequest,
) -> DisruptionResponse:
    """Mutate world state with a real-time disruption and trigger the AI Swarm."""
    _enforce_rate_limit(request)
    engine = _get_engine(request)
    orchestrator = _get_orchestrator(request)
    monitor = _get_monitor(request)
    broadcaster = _get_broadcaster(request)

    disruption_event = engine.trigger_disruption(payload.disruption_type)
    if payload.trigger_swarm:
        swarm_result = orchestrator.run_swarm_cycle(
            trigger_reason=f"Emergency Disruption: {payload.disruption_type.value}",
            force_fallback=payload.force_fallback,
        )
        request.app.state.last_swarm = swarm_result
        monitor.capture_baseline(reset_cooldown=False)
        broadcaster.publish(
            "swarm",
            {"swarm": swarm_result.model_dump(), "monitor": monitor.get_status()},
        )
        return DisruptionResponse(
            **swarm_result.model_dump(),
            disruption_event=disruption_event,
        )

    # Pure disruption injection mode: let AutonomousMonitor detect and react asynchronously
    snap = engine.get_snapshot()
    broadcaster.publish(
        "snapshot",
        {"snapshot": snap.model_dump(), "monitor": monitor.get_status()},
    )
    return DisruptionResponse(
        swarm_id=f"PENDING-{uuid.uuid4().hex[:6].upper()}",
        timestamp=datetime.now(UTC).isoformat(),
        trigger_reason=f"Disruption injected ({payload.disruption_type.value}); awaiting Auto-Monitor",
        execution_mode="fallback",
        total_latency_ms=0,
        parallel_stage_ms=0,
        cache_hit=False,
        agent_traces=[],
        dispatches=[],
        coordinator_rationale="Disruption injected; awaiting AutonomousMonitor evaluation.",
        snapshot=snap,
        disruption_event=disruption_event,
    )


@router.post(
    "/simulate/reset",
    response_model=StateResponse,
    dependencies=[Depends(_require_admin_key)],
)
def reset_simulation(request: Request) -> StateResponse:
    """Reset the simulation back to its deterministic Hyderabad baseline."""
    engine = _get_engine(request)
    orchestrator = _get_orchestrator(request)
    monitor = _get_monitor(request)
    broadcaster = _get_broadcaster(request)

    snapshot = engine.reset()
    orchestrator.clear_cache()
    request.app.state.last_swarm = None
    monitor.capture_baseline(reset_cooldown=True)
    mon_status = monitor.get_status()
    broadcaster.publish(
        "snapshot",
        {"snapshot": snapshot.model_dump(), "last_swarm": None, "monitor": mon_status},
    )
    return StateResponse(snapshot=snapshot, last_swarm=None, monitor=mon_status)


@router.post("/simulate/tick", response_model=StateResponse)
def advance_simulation_tick(
    request: Request,
    payload: TickRequest | None = None,
) -> StateResponse:
    """Advance active EN_ROUTE vehicles smoothly along their assigned routes."""
    req = payload or TickRequest()
    engine = _get_engine(request)
    monitor = _get_monitor(request)
    snapshot = engine.advance_fleet_tick(step_pct=req.step_pct)
    return StateResponse(
        snapshot=snapshot,
        last_swarm=request.app.state.last_swarm,
        monitor=monitor.get_status(),
    )


@router.post(
    "/dispatches/{dispatch_id}/approve",
    response_model=DispatchActionResponse,
    dependencies=[Depends(_require_admin_key)],
)
def approve_dispatch_order(
    request: Request,
    dispatch_id: DispatchIdPath,
) -> DispatchActionResponse:
    """Human operator approves a high-risk dispatch order."""
    engine = _get_engine(request)
    monitor = _get_monitor(request)
    broadcaster = _get_broadcaster(request)
    updated = engine.approve_dispatch(dispatch_id)
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Dispatch '{dispatch_id}' not found.")
    snapshot = engine.get_snapshot()
    if request.app.state.last_swarm is not None:
        request.app.state.last_swarm.snapshot = snapshot
        request.app.state.last_swarm.dispatches = snapshot.dispatches
    broadcaster.publish(
        "snapshot",
        {"snapshot": snapshot.model_dump(), "monitor": monitor.get_status()},
    )
    return DispatchActionResponse(dispatch=updated, snapshot=snapshot)


@router.post(
    "/dispatches/{dispatch_id}/override",
    response_model=DispatchActionResponse,
    dependencies=[Depends(_require_admin_key)],
)
def override_dispatch_route(
    request: Request,
    dispatch_id: DispatchIdPath,
) -> DispatchActionResponse:
    """Human operator overrides a dispatch to its backup safe corridor."""
    engine = _get_engine(request)
    monitor = _get_monitor(request)
    broadcaster = _get_broadcaster(request)
    updated = engine.override_dispatch_route(dispatch_id)
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Dispatch '{dispatch_id}' not found.")
    snapshot = engine.get_snapshot()
    if request.app.state.last_swarm is not None:
        request.app.state.last_swarm.snapshot = snapshot
        request.app.state.last_swarm.dispatches = snapshot.dispatches
    broadcaster.publish(
        "snapshot",
        {"snapshot": snapshot.model_dump(), "monitor": monitor.get_status()},
    )
    return DispatchActionResponse(dispatch=updated, snapshot=snapshot)


@router.post(
    "/dispatches/{dispatch_id}/reject",
    response_model=DispatchActionResponse,
    dependencies=[Depends(_require_admin_key)],
)
def reject_dispatch_order(
    request: Request,
    dispatch_id: DispatchIdPath,
) -> DispatchActionResponse:
    """Human operator rejects a dispatch: releases reserved stock, un-credits camp, frees vehicle."""
    engine = _get_engine(request)
    monitor = _get_monitor(request)
    broadcaster = _get_broadcaster(request)
    updated = engine.reject_dispatch(dispatch_id)
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Dispatch '{dispatch_id}' not found.")
    snapshot = engine.get_snapshot()
    if request.app.state.last_swarm is not None:
        request.app.state.last_swarm.snapshot = snapshot
        request.app.state.last_swarm.dispatches = snapshot.dispatches
    broadcaster.publish(
        "snapshot",
        {"snapshot": snapshot.model_dump(), "monitor": monitor.get_status()},
    )
    return DispatchActionResponse(dispatch=updated, snapshot=snapshot)
