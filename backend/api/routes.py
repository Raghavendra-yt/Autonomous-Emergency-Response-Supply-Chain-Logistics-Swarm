"""FastAPI REST endpoints for AegisSwarm simulation, swarm dispatch, and HITL controls."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException, Request
from pydantic import BaseModel, Field

from backend.agents.orchestrator import SwarmOrchestrator
from backend.agents.schemas import SwarmCycleResponse
from backend.api.rate_limiter import SlidingWindowRateLimiter
from backend.config import get_settings
from backend.engine.models import DispatchOrder, DisruptionType, WorldSnapshot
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


class HealthResponse(BaseModel):
    """System health and model configuration summary."""

    status: str
    service: str
    gemini_configured: bool
    flash_model: str
    pro_model: str
    active_disruption: str | None


class StateResponse(BaseModel):
    """Current world snapshot plus latest swarm reasoning trace."""

    snapshot: WorldSnapshot
    last_swarm: SwarmCycleResponse | None = None


class DispatchRequest(BaseModel):
    """Optional request body for manual swarm dispatch execution."""

    trigger_reason: str = Field(default="Manual Swarm Dispatch Cycle")
    force_fallback: bool = Field(default=False)


class DisruptionRequest(BaseModel):
    """Request payload for triggering one of the 3 emergency scenarios."""

    disruption_type: DisruptionType
    force_fallback: bool = Field(default=False)


class DisruptionResponse(SwarmCycleResponse):
    """Response combining disruption mutation summary and triggered swarm cycle."""

    disruption_event: dict[str, Any]


class TickRequest(BaseModel):
    """Optional payload for advancing vehicle telemetry positions."""

    step_pct: float = Field(default=10.0, ge=1.0, le=50.0)


class DispatchActionResponse(BaseModel):
    """Response after approving or overriding a dispatch order."""

    dispatch: DispatchOrder
    snapshot: WorldSnapshot


def _get_engine(request: Request) -> SimulationEngine:
    return request.app.state.engine


def _get_orchestrator(request: Request) -> SwarmOrchestrator:
    return request.app.state.orchestrator


@router.get("/health", response_model=HealthResponse)
def health_check(request: Request) -> HealthResponse:
    """Return API health, Gemini configuration status, and active disruption flag."""
    settings = get_settings()
    engine = _get_engine(request)
    snap = engine.get_snapshot()
    return HealthResponse(
        status="healthy",
        service="AegisSwarm Emergency Response & Logistics Swarm",
        gemini_configured=settings.gemini_enabled,
        flash_model=settings.gemini_flash_model,
        pro_model=settings.gemini_pro_model,
        active_disruption=snap.active_disruption,
    )


@router.get("/state", response_model=StateResponse)
def get_world_state(request: Request) -> StateResponse:
    """Return full simulation snapshot and most recent 5-agent trace."""
    engine = _get_engine(request)
    return StateResponse(
        snapshot=engine.get_snapshot(),
        last_swarm=request.app.state.last_swarm,
    )


@router.post("/swarm/dispatch", response_model=SwarmCycleResponse)
def run_swarm_dispatch(
    request: Request,
    payload: DispatchRequest = Body(default_factory=DispatchRequest),
) -> SwarmCycleResponse:
    """Execute the 5-agent swarm pipeline and dispatch/reroute relief fleet."""
    _enforce_rate_limit(request)
    orchestrator = _get_orchestrator(request)
    result = orchestrator.run_swarm_cycle(
        trigger_reason=payload.trigger_reason,
        force_fallback=payload.force_fallback,
    )
    request.app.state.last_swarm = result
    return result


@router.post("/simulate/disruption", response_model=DisruptionResponse)
def simulate_disruption(
    request: Request,
    payload: DisruptionRequest,
) -> DisruptionResponse:
    """Mutate world state with a real-time disruption and trigger the AI Swarm."""
    _enforce_rate_limit(request)
    engine = _get_engine(request)
    orchestrator = _get_orchestrator(request)

    disruption_event = engine.trigger_disruption(payload.disruption_type)
    swarm_result = orchestrator.run_swarm_cycle(
        trigger_reason=f"Emergency Disruption: {payload.disruption_type.value}",
        force_fallback=payload.force_fallback,
    )
    request.app.state.last_swarm = swarm_result

    return DisruptionResponse(
        **swarm_result.model_dump(),
        disruption_event=disruption_event,
    )


@router.post("/simulate/reset", response_model=StateResponse)
def reset_simulation(request: Request) -> StateResponse:
    """Reset the simulation back to its deterministic Hyderabad baseline."""
    engine = _get_engine(request)
    orchestrator = _get_orchestrator(request)
    snapshot = engine.reset()
    orchestrator.clear_cache()
    request.app.state.last_swarm = None
    return StateResponse(snapshot=snapshot, last_swarm=None)


@router.post("/simulate/tick", response_model=StateResponse)
def advance_simulation_tick(
    request: Request,
    payload: TickRequest = Body(default_factory=TickRequest),
) -> StateResponse:
    """Advance active EN_ROUTE vehicles smoothly along their assigned routes."""
    engine = _get_engine(request)
    snapshot = engine.advance_fleet_tick(step_pct=payload.step_pct)
    return StateResponse(
        snapshot=snapshot,
        last_swarm=request.app.state.last_swarm,
    )


@router.post("/dispatches/{dispatch_id}/approve", response_model=DispatchActionResponse)
def approve_dispatch_order(
    request: Request,
    dispatch_id: str,
) -> DispatchActionResponse:
    """Human operator approves a high-risk dispatch order."""
    engine = _get_engine(request)
    updated = engine.approve_dispatch(dispatch_id)
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Dispatch '{dispatch_id}' not found.")
    snapshot = engine.get_snapshot()
    if request.app.state.last_swarm is not None:
        request.app.state.last_swarm.snapshot = snapshot
        request.app.state.last_swarm.dispatches = snapshot.dispatches
    return DispatchActionResponse(dispatch=updated, snapshot=snapshot)


@router.post("/dispatches/{dispatch_id}/override", response_model=DispatchActionResponse)
def override_dispatch_route(
    request: Request,
    dispatch_id: str,
) -> DispatchActionResponse:
    """Human operator overrides a dispatch to its backup safe corridor."""
    engine = _get_engine(request)
    updated = engine.override_dispatch_route(dispatch_id)
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Dispatch '{dispatch_id}' not found.")
    snapshot = engine.get_snapshot()
    if request.app.state.last_swarm is not None:
        request.app.state.last_swarm.snapshot = snapshot
        request.app.state.last_swarm.dispatches = snapshot.dispatches
    return DispatchActionResponse(dispatch=updated, snapshot=snapshot)


@router.post("/dispatches/{dispatch_id}/reject", response_model=DispatchActionResponse)
def reject_dispatch_order(
    request: Request,
    dispatch_id: str,
) -> DispatchActionResponse:
    """Human operator rejects a dispatch: releases reserved stock, un-credits camp, frees vehicle."""
    engine = _get_engine(request)
    updated = engine.reject_dispatch(dispatch_id)
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Dispatch '{dispatch_id}' not found.")
    snapshot = engine.get_snapshot()
    if request.app.state.last_swarm is not None:
        request.app.state.last_swarm.snapshot = snapshot
        request.app.state.last_swarm.dispatches = snapshot.dispatches
    return DispatchActionResponse(dispatch=updated, snapshot=snapshot)
