"""Pydantic v2 structured output schemas for all 5 swarm agents."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from backend.engine.models import DispatchOrder, WorldSnapshot


class HazardZone(BaseModel):
    """Identified geographic hazard zone impacting transport corridors."""

    zone_name: str
    hazard_type: Literal["FLASH_FLOOD", "BRIDGE_COLLAPSE", "STORM_SURGE", "CONGESTION"]
    severity: int = Field(ge=1, le=10)
    affected_edge_ids: list[str] = Field(default_factory=list)
    summary: str


class SentinelOutput(BaseModel):
    """Agent 1 (Weather & Hazard Sentinel) structured output."""

    hazard_zones: list[HazardZone] = Field(default_factory=list)
    weather_severity_score: int = Field(ge=1, le=10)
    blocked_edge_ids: list[str] = Field(default_factory=list)
    flooded_edge_ids: list[str] = Field(default_factory=list)
    advisory_summary: str


class AllocationItem(BaseModel):
    """Supply allocation from a specific depot to a specific relief camp."""

    camp_id: str
    camp_name: str
    depot_id: str
    depot_name: str
    water_liters: int = Field(default=0, ge=0)
    trauma_kits: int = Field(default=0, ge=0)
    food_rations: int = Field(default=0, ge=0)
    portable_generators: int = Field(default=0, ge=0)
    estimated_weight_kg: float = Field(default=0.0, ge=0.0)
    priority_reason: str = ""


class ShortfallItem(BaseModel):
    """Unmet camp supply deficit after exhausting feasible depot inventory."""

    camp_id: str
    item_type: Literal["water_liters", "trauma_kits", "food_rations", "portable_generators"]
    requested_qty: int = Field(ge=0)
    allocated_qty: int = Field(ge=0)
    shortfall_qty: int = Field(ge=0)


class ProcurementPlanItem(BaseModel):
    """Planned procurement replenishment order from a regional supplier."""

    supplier_id: str
    supplier_name: str
    destination_id: str
    destination_name: str
    destination_type: Literal["DEPOT", "CAMP"] = "DEPOT"
    water_liters: int = Field(default=0, ge=0)
    trauma_kits: int = Field(default=0, ge=0)
    food_rations: int = Field(default=0, ge=0)
    portable_generators: int = Field(default=0, ge=0)
    eta_minutes: float = Field(default=15.0, ge=0.0)
    rationale: str = ""


class InventoryOutput(BaseModel):
    """Agent 2 (Inventory & Supplier Matcher) structured output."""

    allocations: list[AllocationItem] = Field(default_factory=list)
    shortfalls: list[ShortfallItem] = Field(default_factory=list)
    procurement_orders: list[ProcurementPlanItem] = Field(default_factory=list)
    split_fulfillment_required: bool = False
    split_camps: list[str] = Field(default_factory=list)
    rationale: str


class VehicleReadiness(BaseModel):
    """Evaluated readiness profile for a fleet truck."""

    vehicle_id: str
    assigned_depot: str
    status: str
    max_payload_kg: float = Field(gt=0)
    fuel_range_km: float = Field(gt=0)
    readiness_score: float = Field(ge=0.0, le=100.0)
    recommended_for_camp_id: str | None = None
    notes: str = ""


class FleetOutput(BaseModel):
    """Agent 3 (Fleet & Telemetry Tracker) structured output."""

    ranked_vehicles: list[VehicleReadiness] = Field(default_factory=list)
    available_count: int = Field(ge=0)
    rerouting_count: int = Field(ge=0)
    rationale: str


class RoutePlanSummary(BaseModel):
    """Structured route path returned by the Safe Route & Risk Optimizer."""

    node_ids: list[str] = Field(default_factory=list)
    edge_ids: list[str] = Field(default_factory=list)
    coordinates: list[list[float]] = Field(default_factory=list)
    distance_km: float = Field(default=0.0, ge=0.0)
    eta_minutes: float = Field(default=0.0, ge=0.0)
    route_risk_score: float = Field(default=1.0, ge=1.0, le=10.0)
    uses_flooded_segments: bool = False


class DispatchRoutePlan(BaseModel):
    """Primary and backup safe-route pairing for a candidate convoy."""

    vehicle_id: str
    depot_id: str
    camp_id: str
    primary_route: RoutePlanSummary
    backup_route: RoutePlanSummary | None = None
    avoided_hazards: list[str] = Field(default_factory=list)


class RoutingOutput(BaseModel):
    """Agent 4 (Safe Route & Risk Optimizer) structured output."""

    primary_route: RoutePlanSummary
    backup_route: RoutePlanSummary | None = None
    avoided_hazards: list[str] = Field(default_factory=list)
    route_plans: list[DispatchRoutePlan] = Field(default_factory=list)
    rationale: str


class CoordinatorDispatchDecision(BaseModel):
    """Single synthesized dispatch decision emitted by the Swarm Coordinator."""

    vehicle_id: str
    depot_id: str
    camp_id: str
    water_liters: int = Field(default=0, ge=0)
    trauma_kits: int = Field(default=0, ge=0)
    food_rations: int = Field(default=0, ge=0)
    portable_generators: int = Field(default=0, ge=0)
    route_risk_score: float = Field(ge=1.0, le=10.0)
    requires_human_approval: bool
    approval_status: Literal["APPROVED", "REQUIRES_HUMAN_APPROVAL"]
    alternatives_rejected: list[str] = Field(default_factory=list)
    rationale: str


class CoordinatorOutput(BaseModel):
    """Agent 5 (Swarm Coordinator & Dispatcher) structured output."""

    dispatches: list[CoordinatorDispatchDecision] = Field(default_factory=list)
    decision_rationale: str
    conflicts_resolved: list[str] = Field(default_factory=list)
    swarm_latency_ms: int = Field(ge=0)
    requires_human_review_count: int = Field(default=0, ge=0)


class AgentTraceStep(BaseModel):
    """Observable execution step shown in the Live Swarm Reasoning UI."""

    step_index: int
    agent_name: str
    role: str
    model_used: str
    execution_mode: Literal["gemini", "fallback"]
    inspection_mode: Literal["llm_function_calling", "deterministic_engine_read"] = (
        "deterministic_engine_read"
    )
    fallback_reason: str | None = None
    latency_ms: int = Field(ge=0)
    tools_called: list[str] = Field(default_factory=list)
    engine_reads: list[str] = Field(default_factory=list)
    decision_badges: list[str] = Field(default_factory=list)
    rationale: str
    structured_output: dict[str, Any] = Field(default_factory=dict)


class RevisionRequest(BaseModel):
    """Structured revision feedback sent by Coordinator during negotiation."""

    round_number: int = Field(ge=1)
    target_agent: Literal["Inventory", "Fleet", "Router"]
    failure_type: Literal[
        "PAYLOAD_OVERLOAD",
        "STOCK_EXCEEDED",
        "VEHICLE_UNAVAILABLE",
        "RANGE_EXCEEDED",
        "ROUTE_BLOCKED",
        "NO_ROUTE",
    ]
    vehicle_id: str
    depot_id: str
    camp_id: str
    max_payload_kg: float | None = None
    details: str


class NegotiationEvent(BaseModel):
    """Observable multi-agent negotiation step recorded for the Swarm UI."""

    round_number: int = Field(ge=1)
    from_agent: str
    to_agent: str
    issue_summary: str
    resolution_summary: str


class SwarmCycleResponse(BaseModel):
    """Complete response payload for /api/swarm/dispatch and /api/simulate/disruption."""

    swarm_id: str
    timestamp: str
    trigger_reason: str
    execution_mode: Literal["gemini", "fallback", "hybrid"]
    total_latency_ms: int = Field(ge=0)
    parallel_stage_ms: int = Field(default=0, ge=0)
    cache_hit: bool = False
    agent_traces: list[AgentTraceStep]
    negotiation_log: list[NegotiationEvent] = Field(default_factory=list)
    dispatches: list[DispatchOrder]
    coordinator_rationale: str
    snapshot: WorldSnapshot
