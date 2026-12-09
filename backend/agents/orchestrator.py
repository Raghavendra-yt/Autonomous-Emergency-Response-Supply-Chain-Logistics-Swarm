"""5-Agent Collaborative Swarm Orchestrator for AegisSwarm."""

from __future__ import annotations

import asyncio
import hashlib
import json
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from backend.agents.fallback_solvers import (
    solve_coordinator_fallback,
    solve_fleet_fallback,
    solve_inventory_fallback,
    solve_routing_fallback,
    solve_sentinel_fallback,
)
from backend.agents.gemini_runner import AgentRunResult, GeminiAgentRunner
from backend.agents.negotiation import (
    format_revision_resolution,
    validate_coordinator_draft,
)
from backend.agents.sanitizers import (
    sanitize_inventory_output,
    sanitize_routing_output,
)
from backend.agents.schemas import (
    AgentTraceStep,
    CoordinatorOutput,
    FleetOutput,
    InventoryOutput,
    NegotiationEvent,
    RevisionRequest,
    RoutingOutput,
    SentinelOutput,
    SwarmCycleResponse,
)
from backend.agents.tools import SwarmToolSuite
from backend.config import Settings, get_settings
from backend.engine.constants import (
    HUMAN_APPROVAL_RISK_THRESHOLD,
    MAX_NEGOTIATION_ROUNDS,
    MAX_RESPONSE_CACHE_ENTRIES,
)
from backend.engine.models import (
    DispatchApprovalStatus,
    DispatchOrder,
    ProcurementOrder,
    ProcurementStatus,
    RouteOption,
    SupplyBundle,
)
from backend.engine.simulator import SimulationEngine


@dataclass
class _CycleContext:
    """Immutable trigger parameters shared across a single swarm cycle execution."""

    state_hash: str
    trigger_reason: str
    force_fallback: bool
    use_cache: bool
    pipeline_start_ns: int


@dataclass
class _TraceSpec:
    """Declarative specification for constructing one ordered AgentTraceStep."""

    step_index: int
    agent_name: str
    role: str
    res: AgentRunResult[Any]
    tools_log: list[str]
    engine_reads: list[str]
    decision_badges: list[str]
    rationale: str
    structured_output: dict[str, Any]


@dataclass
class _Stage1Outputs:
    """Bundled outputs from concurrent Stage 1 specialist execution."""

    sentinel_res: AgentRunResult[SentinelOutput]
    sentinel_tools: list[str]
    inv_res: AgentRunResult[InventoryOutput]
    inv_tools: list[str]
    fleet_res: AgentRunResult[FleetOutput]
    fleet_tools: list[str]
    parallel_ms: int


@dataclass
class _NegotiationOutcome:
    """Consolidated agent outputs after Coordinator validation & revision rounds."""

    inv_res: AgentRunResult[InventoryOutput]
    inv_out: InventoryOutput
    inv_tools: list[str]
    fleet_res: AgentRunResult[FleetOutput]
    fleet_out: FleetOutput
    fleet_tools: list[str]
    route_res: AgentRunResult[RoutingOutput]
    route_out: RoutingOutput
    route_tools: list[str]
    coord_res: AgentRunResult[CoordinatorOutput]
    coord_out: CoordinatorOutput
    coord_tools: list[str]
    negotiation_log: list[NegotiationEvent]
    negotiation_conflicts: list[str]
    modes_seen: set[str]


class SwarmOrchestrator:
    """Coordinates the 5-agent disaster logistics pipeline with strict invariants."""

    def __init__(
        self,
        engine: SimulationEngine,
        settings: Settings | None = None,
    ) -> None:
        self.engine = engine
        self.settings = settings or get_settings()
        self.runner = GeminiAgentRunner(self.settings)
        self.tool_suite = SwarmToolSuite(self.engine)
        self._cache_lock = threading.Lock()
        self._response_cache: dict[str, tuple[float, SwarmCycleResponse]] = {}
        self._metrics_lock = threading.Lock()
        self._total_cycles: int = 0
        self._fallback_cycles: int = 0
        self._fallback_agent_steps: int = 0
        self._cache_hits: int = 0
        self._latency_sum_ms: int = 0

    def get_metrics(self) -> dict[str, Any]:
        """Return thread-safe swarm execution and latency metrics."""
        with self._metrics_lock:
            cycles = self._total_cycles
            avg_latency = round(self._latency_sum_ms / cycles, 2) if cycles > 0 else 0.0
            return {
                "swarm_cycles": cycles,
                "fallbacks": self._fallback_cycles,
                "fallback_agent_steps": self._fallback_agent_steps,
                "cache_hits": self._cache_hits,
                "avg_latency_ms": avg_latency,
            }

    def _record_cycle_metrics(
        self,
        response: SwarmCycleResponse,
        *,
        from_cache: bool,
    ) -> None:
        """Update cumulative telemetry counters for executed or cached swarm cycles."""
        fallback_steps = sum(
            1 for trace in response.agent_traces if trace.execution_mode == "fallback"
        )
        used_fallback = response.execution_mode in ("fallback", "hybrid") or fallback_steps > 0
        with self._metrics_lock:
            self._total_cycles += 1
            if from_cache:
                self._cache_hits += 1
            if used_fallback:
                self._fallback_cycles += 1
            self._fallback_agent_steps += fallback_steps
            self._latency_sum_ms += int(response.total_latency_ms)

    def clear_cache(self) -> None:
        """Invalidate the short-lived world-state response cache."""
        with self._cache_lock:
            self._response_cache.clear()

    def _compute_state_hash(self, trigger_reason: str, force_fallback: bool) -> str:
        """Compute deterministic SHA-256 fingerprint of current operational world state."""
        snap = self.engine.get_snapshot()
        fingerprint = {
            "trigger_reason": trigger_reason,
            "force_fallback": force_fallback,
            "active_disruption": snap.active_disruption,
            "weather_severity": snap.weather.severity_score,
            "depots": [
                (d.id, d.inventory.as_dict(), d.reserved.as_dict()) for d in snap.depots
            ],
            "suppliers": [
                (s.id, s.catalogue.as_dict()) for s in snap.suppliers
            ],
            "camps": [
                (c.id, c.severity.value, c.demands.as_dict(), c.fulfilled.as_dict())
                for c in snap.camps
            ],
            "vehicles": [
                (v.id, v.status.value, v.current_node_id, v.assigned_camp_id)
                for v in snap.vehicles
            ],
            "edges": [(e.id, e.status.value) for e in snap.edges],
            "pending_dispatches": [
                (d.dispatch_id, d.approval_status.value) for d in snap.dispatches
            ],
            "procurement": [
                (p.order_id, p.status.value) for p in snap.procurement_orders
            ],
        }
        encoded = json.dumps(fingerprint, sort_keys=True).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def _sanitize_inventory_output(self, inv: InventoryOutput) -> InventoryOutput:
        """Clamp LLM allocations so cumulative depot withdrawals never exceed stock."""
        return sanitize_inventory_output(self.engine, inv)

    def _apply_procurement_plans(self, inv_out: InventoryOutput) -> list[ProcurementOrder]:
        """Materialize and apply inventory agent procurement plans in the SimulationEngine."""
        if not inv_out.procurement_orders:
            return []
        now_iso = datetime.now(UTC).isoformat()
        orders: list[ProcurementOrder] = []
        for idx, plan in enumerate(inv_out.procurement_orders, start=1):
            items = SupplyBundle(
                water_liters=plan.water_liters,
                trauma_kits=plan.trauma_kits,
                food_rations=plan.food_rations,
                portable_generators=plan.portable_generators,
            )
            if items.is_empty():
                continue
            orders.append(
                ProcurementOrder(
                    order_id=f"PRC-{uuid.uuid4().hex[:6].upper()}-{idx}",
                    supplier_id=plan.supplier_id,
                    supplier_name=plan.supplier_name,
                    destination_id=plan.destination_id,
                    destination_name=plan.destination_name,
                    destination_type=plan.destination_type,
                    items=items,
                    quantity=items.total_units(),
                    eta_minutes=plan.eta_minutes,
                    progress_pct=0.0,
                    status=ProcurementStatus.PLACED,
                    rationale=plan.rationale,
                    created_at=now_iso,
                )
            )
        return self.engine.place_procurement_orders(orders)

    def _sanitize_routing_output(
        self,
        routing: RoutingOutput,
        sentinel: SentinelOutput,
        inventory: InventoryOutput,
        fleet: FleetOutput,
    ) -> RoutingOutput:
        """Guarantee every planned route uses valid graph coordinates and zero BLOCKED edges."""
        return sanitize_routing_output(self.engine, routing, sentinel, inventory, fleet)

    @staticmethod
    def _route_option_from_plan(plan_route: Any, avoided_hazards: list[str]) -> RouteOption:
        """Convert schema route geometry into an engine RouteOption instance."""
        return RouteOption(
            node_ids=plan_route.node_ids,
            edge_ids=plan_route.edge_ids,
            coordinates=plan_route.coordinates,
            distance_km=plan_route.distance_km,
            eta_minutes=plan_route.eta_minutes,
            route_risk_score=plan_route.route_risk_score,
            uses_flooded_segments=plan_route.uses_flooded_segments,
            avoided_hazards=avoided_hazards,
        )

    def _build_dispatch_orders(
        self,
        coordinator: CoordinatorOutput,
        routing: RoutingOutput,
    ) -> list[DispatchOrder]:
        """Materialize final DispatchOrder models and enforce risk > 7 approval rule."""
        snap = self.engine.get_snapshot()
        depot_map = {d.id: d for d in snap.depots}
        camp_map = {c.id: c for c in snap.camps}
        plan_by_vehicle = {p.vehicle_id: p for p in routing.route_plans}
        graph = self.engine.get_graph()
        now_iso = datetime.now(UTC).isoformat()

        orders: list[DispatchOrder] = []
        for idx, dec in enumerate(coordinator.dispatches, start=1):
            depot = depot_map.get(dec.depot_id)
            camp = camp_map.get(dec.camp_id)
            if depot is None or camp is None:
                continue

            plan = plan_by_vehicle.get(dec.vehicle_id)
            if plan is not None:
                primary_route = self._route_option_from_plan(
                    plan.primary_route, plan.avoided_hazards
                )
                backup_route = (
                    self._route_option_from_plan(plan.backup_route, plan.avoided_hazards)
                    if plan.backup_route
                    else None
                )
            else:
                primary_opt, backup_opt = graph.find_primary_and_backup_routes(
                    depot.node_id,
                    camp.node_id,
                    weather_severity=snap.weather.severity_score,
                )
                if primary_opt is None:
                    continue
                primary_route, backup_route = primary_opt, backup_opt

            risk = round(primary_route.route_risk_score, 2)
            requires_approval = risk > HUMAN_APPROVAL_RISK_THRESHOLD
            approval_status = (
                DispatchApprovalStatus.REQUIRES_HUMAN_APPROVAL
                if requires_approval
                else DispatchApprovalStatus.APPROVED
            )

            cargo = SupplyBundle(
                water_liters=max(0, dec.water_liters),
                trauma_kits=max(0, dec.trauma_kits),
                food_rations=max(0, dec.food_rations),
                portable_generators=max(0, dec.portable_generators),
            )
            if cargo.is_empty():
                continue

            orders.append(
                DispatchOrder(
                    dispatch_id=f"DSP-{uuid.uuid4().hex[:6].upper()}-{idx}",
                    vehicle_id=dec.vehicle_id,
                    depot_id=depot.id,
                    depot_name=depot.name,
                    camp_id=camp.id,
                    camp_name=camp.name,
                    cargo=cargo,
                    cargo_weight_kg=cargo.total_weight_kg(),
                    primary_route=primary_route,
                    backup_route=backup_route,
                    route_risk_score=risk,
                    requires_human_approval=requires_approval,
                    approval_status=approval_status,
                    stock_committed=not requires_approval,
                    alternatives_rejected=dec.alternatives_rejected,
                    rationale=dec.rationale,
                    created_at=now_iso,
                )
            )
        return orders

    @staticmethod
    def _format_revision_prompt(revision_requests: list[RevisionRequest] | None) -> str:
        """Format Coordinator revision feedback for downstream agent re-runs."""
        if not revision_requests:
            return ""
        payload = json.dumps([r.model_dump() for r in revision_requests])
        return f"\nREVISION FEEDBACK FROM COORDINATOR:\n{payload}"

    def _run_sentinel(
        self, trigger_reason: str, force_fallback: bool
    ) -> tuple[AgentRunResult[SentinelOutput], list[str]]:
        """Execute Stage 1 Weather & Hazard Sentinel agent."""
        tools_log: list[str] = []
        tools = self.tool_suite.build_sentinel_tools(tools_log)
        res = self.runner.run_structured_agent_detailed(
            model_name=self.settings.gemini_flash_model,
            system_instruction=(
                "You are the Weather & Hazard Sentinel Agent in AegisSwarm. "
                "Inspect live weather telemetry and road network hazards using tools, "
                "then output structured hazard_zones, weather_severity_score (1-10), and blocked/flooded edge IDs."
            ),
            user_prompt=(
                f"Trigger context: {trigger_reason}. Inspect current weather and road segment hazards "
                "across the Hyderabad/Telangana disaster network."
            ),
            tools=tools,
            output_schema=SentinelOutput,
            fallback_fn=lambda: solve_sentinel_fallback(self.engine),
            force_fallback=force_fallback,
        )
        return res, tools_log

    def _run_inventory(
        self,
        trigger_reason: str,
        force_fallback: bool,
        revision_requests: list[RevisionRequest] | None = None,
    ) -> tuple[AgentRunResult[InventoryOutput], list[str]]:
        """Execute Inventory & Supplier Matcher agent with optional Coordinator feedback."""
        tools_log: list[str] = []
        tools = self.tool_suite.build_inventory_tools(tools_log)
        rev_note = self._format_revision_prompt(revision_requests)
        res = self.runner.run_structured_agent_detailed(
            model_name=self.settings.gemini_flash_model,
            system_instruction=(
                "You are the Inventory & Supplier Matcher Agent in AegisSwarm. "
                "Query live depot stock and camp demands. Prioritize CRITICAL camps first, "
                "never allocate more than available depot stock, respect any Coordinator payload revision caps, "
                "and use multi-depot split fulfillment or supplier procurement if needed."
            ),
            user_prompt=(
                f"Trigger context: {trigger_reason}. "
                f"Match regional depot stock against unfulfilled camp demands.{rev_note}"
            ),
            tools=tools,
            output_schema=InventoryOutput,
            fallback_fn=lambda: solve_inventory_fallback(
                self.engine, revision_requests=revision_requests
            ),
            force_fallback=force_fallback,
        )
        return res, tools_log

    def _run_fleet(
        self,
        trigger_reason: str,
        force_fallback: bool,
        inventory_output: InventoryOutput | None = None,
        revision_requests: list[RevisionRequest] | None = None,
    ) -> tuple[AgentRunResult[FleetOutput], list[str]]:
        """Execute Fleet & Telemetry Tracker agent across TRK-01..TRK-06."""
        tools_log: list[str] = []
        tools = self.tool_suite.build_fleet_tools(tools_log)
        rev_note = self._format_revision_prompt(revision_requests)
        res = self.runner.run_structured_agent_detailed(
            model_name=self.settings.gemini_flash_model,
            system_instruction=(
                "You are the Fleet & Telemetry Tracker Agent in AegisSwarm. "
                "Inspect live vehicle status, payload capacities, fuel ranges, and depot locations, "
                "then rank vehicles TRK-01..TRK-06 by readiness."
            ),
            user_prompt=(
                f"Trigger context: {trigger_reason}. "
                f"Evaluate fleet telemetry, payload limits, and depot readiness across TRK-01..TRK-06.{rev_note}"
            ),
            tools=tools,
            output_schema=FleetOutput,
            fallback_fn=lambda: solve_fleet_fallback(
                self.engine, inventory_output, revision_requests=revision_requests
            ),
            force_fallback=force_fallback,
        )
        return res, tools_log

    def _run_routing(
        self,
        sentinel_out: SentinelOutput,
        inv_out: InventoryOutput,
        fleet_out: FleetOutput,
        force_fallback: bool,
        revision_requests: list[RevisionRequest] | None = None,
    ) -> tuple[AgentRunResult[RoutingOutput], list[str]]:
        """Execute Safe Route & Risk Optimizer agent avoiding BLOCKED/FLOODED edges."""
        tools_log: list[str] = []
        tools = self.tool_suite.build_routing_tools(tools_log)
        rev_note = self._format_revision_prompt(revision_requests)
        res = self.runner.run_structured_agent_detailed(
            model_name=self.settings.gemini_flash_model,
            system_instruction=(
                "You are the Safe Route & Risk Optimizer Agent in AegisSwarm. "
                "Use compute_safe_route_between and get_road_segments_status to compute primary and backup "
                "routes avoiding BLOCKED and FLOODED corridors."
            ),
            user_prompt=(
                f"Blocked edges: {sentinel_out.blocked_edge_ids}; Flooded edges: {sentinel_out.flooded_edge_ids}.\n"
                f"Top Allocations: {json.dumps([a.model_dump() for a in inv_out.allocations[:4]])}\n"
                f"Ranked Vehicles: {json.dumps([v.model_dump() for v in fleet_out.ranked_vehicles])}\n"
                f"Compute safe primary and backup route plans for rerouting and ready trucks.{rev_note}"
            ),
            tools=tools,
            output_schema=RoutingOutput,
            fallback_fn=lambda: solve_routing_fallback(
                self.engine,
                sentinel_out,
                inv_out,
                fleet_out,
                revision_requests=revision_requests,
            ),
            force_fallback=force_fallback,
        )
        return res, tools_log

    def _validate_coordinator_draft(
        self,
        coord_out: CoordinatorOutput,
        route_out: RoutingOutput,
        round_number: int,
    ) -> list[RevisionRequest]:
        """Validate every drafted dispatch against stock, payload, range, and blocked roads."""
        return validate_coordinator_draft(self.engine, coord_out, route_out, round_number)

    def _get_cached_cycle(self, state_hash: str) -> SwarmCycleResponse | None:
        """Return a deep-copied cached swarm response if state matches within TTL."""
        ttl = self.settings.swarm_cache_ttl_seconds
        if ttl <= 0:
            return None
        now_mono = time.monotonic()
        with self._cache_lock:
            cached = self._response_cache.get(state_hash)
            if cached is None:
                return None
            cached_ts, cached_resp = cached
            if now_mono - cached_ts > ttl:
                self._response_cache.pop(state_hash, None)
                return None
            hit = cached_resp.model_copy(deep=True)
            hit.cache_hit = True
            hit.snapshot = self.engine.get_snapshot()
            self._record_cycle_metrics(hit, from_cache=True)
            return hit

    def _store_cached_cycle(self, state_hash: str, response: SwarmCycleResponse) -> None:
        """Evict stale entries and store a deep copy of the cycle response under cache lock."""
        ttl = self.settings.swarm_cache_ttl_seconds
        if ttl <= 0:
            return
        now_mono = time.monotonic()
        with self._cache_lock:
            expired = [k for k, (ts, _) in self._response_cache.items() if now_mono - ts > ttl]
            for k in expired:
                self._response_cache.pop(k, None)
            if len(self._response_cache) >= MAX_RESPONSE_CACHE_ENTRIES:
                oldest_key = min(self._response_cache.items(), key=lambda item: item[1][0])[0]
                self._response_cache.pop(oldest_key, None)
            self._response_cache[state_hash] = (now_mono, response.model_copy(deep=True))

    def _run_stage1_parallel(self, ctx: _CycleContext) -> _Stage1Outputs:
        """Run independent Stage 1 agents (Sentinel, Inventory, Fleet) concurrently."""
        start_ns = time.perf_counter_ns()
        with ThreadPoolExecutor(max_workers=3) as pool:
            fut_s = pool.submit(self._run_sentinel, ctx.trigger_reason, ctx.force_fallback)
            fut_i = pool.submit(self._run_inventory, ctx.trigger_reason, ctx.force_fallback)
            fut_f = pool.submit(self._run_fleet, ctx.trigger_reason, ctx.force_fallback)
            sentinel_res, sentinel_tools = fut_s.result()
            inv_res, inv_tools = fut_i.result()
            fleet_res, fleet_tools = fut_f.result()
        parallel_ms = max(1, int((time.perf_counter_ns() - start_ns) / 1_000_000))
        return _Stage1Outputs(
            sentinel_res=sentinel_res,
            sentinel_tools=sentinel_tools,
            inv_res=inv_res,
            inv_tools=inv_tools,
            fleet_res=fleet_res,
            fleet_tools=fleet_tools,
            parallel_ms=parallel_ms,
        )

    async def _run_stage1_parallel_async(self, ctx: _CycleContext) -> _Stage1Outputs:
        """Run Sentinel, Inventory, and Fleet concurrently via asyncio.gather."""
        start_ns = time.perf_counter_ns()
        (
            (sentinel_res, sentinel_tools),
            (inv_res, inv_tools),
            (fleet_res, fleet_tools),
        ) = await asyncio.gather(
            asyncio.to_thread(self._run_sentinel, ctx.trigger_reason, ctx.force_fallback),
            asyncio.to_thread(self._run_inventory, ctx.trigger_reason, ctx.force_fallback),
            asyncio.to_thread(self._run_fleet, ctx.trigger_reason, ctx.force_fallback),
        )
        parallel_ms = max(1, int((time.perf_counter_ns() - start_ns) / 1_000_000))
        return _Stage1Outputs(
            sentinel_res=sentinel_res,
            sentinel_tools=sentinel_tools,
            inv_res=inv_res,
            inv_tools=inv_tools,
            fleet_res=fleet_res,
            fleet_tools=fleet_tools,
            parallel_ms=parallel_ms,
        )

    def _draft_coordinator(
        self,
        ctx: _CycleContext,
        stage_outputs: tuple[SentinelOutput, InventoryOutput, FleetOutput, RoutingOutput],
        coord_tools: list[Any],
    ) -> AgentRunResult[CoordinatorOutput]:
        """Invoke the Swarm Coordinator agent (or deterministic solver) on specialist outputs."""
        sentinel_out, inv_out, fleet_out, route_out = stage_outputs
        elapsed_ms = max(1, int((time.perf_counter_ns() - ctx.pipeline_start_ns) / 1_000_000))
        return self.runner.run_structured_agent_detailed(
            model_name=self.settings.gemini_pro_model,
            system_instruction=(
                "You are the Swarm Coordinator & Dispatcher Agent for AegisSwarm. "
                "Synthesize outputs from Sentinel, Inventory, Fleet, and Router agents. Resolve conflicts "
                "in favor of CRITICAL camps, validate constraints using tools, explain why chosen routes and "
                "depots beat rejected alternatives, and flag any dispatch with route_risk_score > 7 as REQUIRES_HUMAN_APPROVAL."
            ),
            user_prompt=(
                f"Trigger: {ctx.trigger_reason}\n"
                f"Sentinel: {sentinel_out.model_dump_json()}\n"
                f"Inventory: {inv_out.model_dump_json()}\n"
                f"Fleet: {fleet_out.model_dump_json()}\n"
                f"Routing: {route_out.model_dump_json()}\n"
                "Produce final conflict-free Dispatch decisions and transparent Decision Rationale."
            ),
            tools=coord_tools,
            output_schema=CoordinatorOutput,
            fallback_fn=lambda: solve_coordinator_fallback(
                self.engine, sentinel_out, inv_out, fleet_out, route_out, latency_ms=elapsed_ms
            ),
            force_fallback=ctx.force_fallback,
        )

    @staticmethod
    def _make_trace_step(spec: _TraceSpec) -> AgentTraceStep:
        """Build an AgentTraceStep keeping LLM tool calls separate from deterministic reads."""
        is_gemini = spec.res.execution_mode == "gemini"
        return AgentTraceStep(
            step_index=spec.step_index,
            agent_name=spec.agent_name,
            role=spec.role,
            model_used=spec.res.model_used,
            execution_mode=spec.res.execution_mode,  # type: ignore[arg-type]
            inspection_mode="llm_function_calling" if is_gemini else "deterministic_engine_read",
            fallback_reason=spec.res.fallback_reason,
            latency_ms=spec.res.latency_ms,
            tools_called=list(dict.fromkeys(spec.tools_log)) if is_gemini else [],
            engine_reads=[] if is_gemini else spec.engine_reads,
            decision_badges=spec.decision_badges,
            rationale=spec.rationale,
            structured_output=spec.structured_output,
        )

    def _apply_negotiation_round(
        self,
        ctx: _CycleContext,
        sentinel_out: SentinelOutput,
        outcome: _NegotiationOutcome,
        reqs: list[RevisionRequest],
        accumulated_revisions: list[RevisionRequest],
    ) -> None:
        """Re-run only the specialist agents targeted by Coordinator revision feedback."""
        accumulated_revisions.extend(reqs)
        targets = {r.target_agent for r in reqs}

        if "Inventory" in targets:
            outcome.inv_res, outcome.inv_tools = self._run_inventory(
                ctx.trigger_reason, ctx.force_fallback, revision_requests=accumulated_revisions
            )
            outcome.inv_out = self._sanitize_inventory_output(outcome.inv_res.output)
            outcome.modes_seen.add(outcome.inv_res.execution_mode)

        if "Fleet" in targets:
            outcome.fleet_res, outcome.fleet_tools = self._run_fleet(
                ctx.trigger_reason,
                ctx.force_fallback,
                inventory_output=outcome.inv_out,
                revision_requests=accumulated_revisions,
            )
            outcome.fleet_out = outcome.fleet_res.output
            outcome.modes_seen.add(outcome.fleet_res.execution_mode)

        if targets & {"Router", "Inventory", "Fleet"}:
            outcome.route_res, outcome.route_tools = self._run_routing(
                sentinel_out,
                outcome.inv_out,
                outcome.fleet_out,
                ctx.force_fallback,
                revision_requests=accumulated_revisions,
            )
            outcome.route_out = self._sanitize_routing_output(
                outcome.route_res.output, sentinel_out, outcome.inv_out, outcome.fleet_out
            )
            outcome.modes_seen.add(outcome.route_res.execution_mode)

        for req in reqs:
            res_text = format_revision_resolution(req)
            outcome.negotiation_log.append(
                NegotiationEvent(
                    round_number=req.round_number,
                    from_agent="Coordinator",
                    to_agent=req.target_agent,
                    issue_summary=req.details,
                    resolution_summary=res_text,
                )
            )
            outcome.negotiation_conflicts.append(
                f"[Round {req.round_number}] Coordinator -> {req.target_agent}: "
                f"{req.details} -> {res_text}"
            )

    def _run_negotiation_rounds(
        self,
        ctx: _CycleContext,
        stage1: _Stage1Outputs,
    ) -> _NegotiationOutcome:
        """Draft Coordinator plan and iteratively resolve constraint conflicts (up to max rounds)."""
        sentinel_out = stage1.sentinel_res.output
        inv_out = self._sanitize_inventory_output(stage1.inv_res.output)
        fleet_out = stage1.fleet_res.output
        route_res, route_tools = self._run_routing(
            sentinel_out, inv_out, fleet_out, ctx.force_fallback
        )
        route_out = self._sanitize_routing_output(route_res.output, sentinel_out, inv_out, fleet_out)

        modes_seen: set[str] = {
            stage1.sentinel_res.execution_mode,
            stage1.inv_res.execution_mode,
            stage1.fleet_res.execution_mode,
            route_res.execution_mode,
        }
        coord_tools: list[str] = []
        coord_tool_fns = self.tool_suite.build_coordinator_tools(coord_tools)
        coord_res = self._draft_coordinator(
            ctx, (sentinel_out, inv_out, fleet_out, route_out), coord_tool_fns
        )
        modes_seen.add(coord_res.execution_mode)

        outcome = _NegotiationOutcome(
            inv_res=stage1.inv_res,
            inv_out=inv_out,
            inv_tools=stage1.inv_tools,
            fleet_res=stage1.fleet_res,
            fleet_out=fleet_out,
            fleet_tools=stage1.fleet_tools,
            route_res=route_res,
            route_out=route_out,
            route_tools=route_tools,
            coord_res=coord_res,
            coord_out=coord_res.output,
            coord_tools=coord_tools,
            negotiation_log=[],
            negotiation_conflicts=[],
            modes_seen=modes_seen,
        )
        accumulated_revisions: list[RevisionRequest] = []
        for round_num in range(1, MAX_NEGOTIATION_ROUNDS + 1):
            reqs = self._validate_coordinator_draft(
                outcome.coord_out, outcome.route_out, round_number=round_num
            )
            if not reqs:
                break
            self._apply_negotiation_round(ctx, sentinel_out, outcome, reqs, accumulated_revisions)
            outcome.coord_res = self._draft_coordinator(
                ctx,
                (sentinel_out, outcome.inv_out, outcome.fleet_out, outcome.route_out),
                coord_tool_fns,
            )
            outcome.coord_out = outcome.coord_res.output
            outcome.modes_seen.add(outcome.coord_res.execution_mode)

        outcome.coord_out.conflicts_resolved = list(
            dict.fromkeys(list(outcome.coord_out.conflicts_resolved) + outcome.negotiation_conflicts)
        )
        return outcome

    def _build_all_traces(
        self,
        stage1: _Stage1Outputs,
        outcome: _NegotiationOutcome,
        applied_orders: list[DispatchOrder],
        placed_procurements: list[ProcurementOrder],
        total_latency_ms: int,
    ) -> list[AgentTraceStep]:
        """Assemble the ordered 5-step execution trace across all specialist agents and Coordinator."""
        sentinel_out = stage1.sentinel_res.output
        inv_out = outcome.inv_out
        fleet_out = outcome.fleet_out
        route_out = outcome.route_out
        coord_out = outcome.coord_out
        review_count = sum(1 for o in applied_orders if o.requires_human_approval)

        return [
            self._make_trace_step(
                _TraceSpec(
                    1,
                    "Weather & Hazard Sentinel",
                    "Sentinel",
                    stage1.sentinel_res,
                    stage1.sentinel_tools,
                    ["engine.weather", "engine.edges"],
                    [
                        f"Weather {sentinel_out.weather_severity_score}/10",
                        f"{len(sentinel_out.blocked_edge_ids)} Blocked",
                        f"{len(sentinel_out.flooded_edge_ids)} Flooded",
                    ],
                    sentinel_out.advisory_summary,
                    sentinel_out.model_dump(),
                )
            ),
            self._make_trace_step(
                _TraceSpec(
                    2,
                    "Inventory & Supplier Matcher",
                    "Inventory",
                    outcome.inv_res,
                    outcome.inv_tools,
                    ["engine.depots", "engine.camps", "engine.suppliers", "engine.graph"],
                    [
                        f"{len(inv_out.allocations)} Allocations",
                        "Split Fulfillment"
                        if inv_out.split_fulfillment_required
                        else "Single-Depot Match",
                        f"{len(inv_out.shortfalls)} Shortfalls",
                        f"{len(placed_procurements)} Procurements",
                    ],
                    inv_out.rationale,
                    inv_out.model_dump(),
                )
            ),
            self._make_trace_step(
                _TraceSpec(
                    3,
                    "Fleet & Telemetry Tracker",
                    "Fleet",
                    outcome.fleet_res,
                    outcome.fleet_tools,
                    ["engine.vehicles", "engine.depots"],
                    [
                        f"{fleet_out.available_count} Actionable Trucks",
                        f"{fleet_out.rerouting_count} Rerouting",
                        f"Top: {fleet_out.ranked_vehicles[0].vehicle_id}"
                        if fleet_out.ranked_vehicles
                        else "No Fleet",
                    ],
                    fleet_out.rationale,
                    fleet_out.model_dump(),
                )
            ),
            self._make_trace_step(
                _TraceSpec(
                    4,
                    "Safe Route & Risk Optimizer",
                    "Router",
                    outcome.route_res,
                    outcome.route_tools,
                    ["engine.graph.find_primary_and_backup_routes", "engine.edges"],
                    [
                        f"{len(route_out.route_plans)} Safe Paths",
                        f"Top Risk {route_out.primary_route.route_risk_score}/10",
                        f"{len(route_out.avoided_hazards)} Hazards Avoided",
                    ],
                    route_out.rationale,
                    route_out.model_dump(),
                )
            ),
            self._make_trace_step(
                _TraceSpec(
                    5,
                    "Swarm Coordinator & Dispatcher",
                    "Coordinator",
                    outcome.coord_res,
                    outcome.coord_tools,
                    ["engine.snapshot", "engine.validate_dispatch_constraints"],
                    [
                        f"{len(applied_orders)} Dispatches",
                        f"{len(outcome.negotiation_log)} Negotiations"
                        if outcome.negotiation_log
                        else "0 Conflicts",
                        f"{review_count} Human Review"
                        if review_count
                        else "All Auto-Cleared",
                        f"{total_latency_ms} ms Total",
                    ],
                    coord_out.decision_rationale,
                    coord_out.model_dump(),
                )
            ),
        ]

    def _finalize_from_stage1(
        self, ctx: _CycleContext, stage1: _Stage1Outputs
    ) -> SwarmCycleResponse:
        """Complete routing, bounded negotiation, state application, caching, and response assembly."""
        outcome = self._run_negotiation_rounds(ctx, stage1)
        placed_procurements = self._apply_procurement_plans(outcome.inv_out)
        dispatch_orders = self._build_dispatch_orders(outcome.coord_out, outcome.route_out)
        if not dispatch_orders and outcome.route_out.route_plans:
            elapsed_ms = max(1, int((time.perf_counter_ns() - ctx.pipeline_start_ns) / 1_000_000))
            outcome.coord_out = solve_coordinator_fallback(
                self.engine,
                stage1.sentinel_res.output,
                outcome.inv_out,
                outcome.fleet_out,
                outcome.route_out,
                latency_ms=elapsed_ms,
            )
            outcome.coord_out.conflicts_resolved = list(
                dict.fromkeys(
                    list(outcome.coord_out.conflicts_resolved) + outcome.negotiation_conflicts
                )
            )
            dispatch_orders = self._build_dispatch_orders(outcome.coord_out, outcome.route_out)

        total_latency_ms = max(1, int((time.perf_counter_ns() - ctx.pipeline_start_ns) / 1_000_000))
        applied_orders = self.engine.apply_dispatch_plan(dispatch_orders, total_latency_ms)
        traces = self._build_all_traces(
            stage1, outcome, applied_orders, placed_procurements, total_latency_ms
        )

        overall_mode: Any = (
            "gemini"
            if outcome.modes_seen == {"gemini"}
            else ("fallback" if outcome.modes_seen == {"fallback"} else "hybrid")
        )
        response = SwarmCycleResponse(
            swarm_id=f"SWARM-{uuid.uuid4().hex[:8].upper()}",
            timestamp=datetime.now(UTC).isoformat(),
            trigger_reason=ctx.trigger_reason,
            execution_mode=overall_mode,
            total_latency_ms=total_latency_ms,
            parallel_stage_ms=stage1.parallel_ms,
            cache_hit=False,
            agent_traces=traces,
            negotiation_log=outcome.negotiation_log,
            dispatches=applied_orders,
            coordinator_rationale=outcome.coord_out.decision_rationale,
            snapshot=self.engine.get_snapshot(),
        )
        if ctx.use_cache:
            self._store_cached_cycle(ctx.state_hash, response)
        self._record_cycle_metrics(response, from_cache=False)
        return response

    async def run_swarm_cycle_async(
        self,
        *,
        trigger_reason: str = "Manual Swarm Dispatch Cycle",
        force_fallback: bool = False,
        use_cache: bool = True,
    ) -> SwarmCycleResponse:
        """Execute Stage 1 concurrently via asyncio.gather then Router & Coordinator."""
        state_hash = self._compute_state_hash(trigger_reason, force_fallback)
        if use_cache:
            cached_hit = self._get_cached_cycle(state_hash)
            if cached_hit is not None:
                return cached_hit

        ctx = _CycleContext(
            state_hash=state_hash,
            trigger_reason=trigger_reason,
            force_fallback=force_fallback,
            use_cache=use_cache,
            pipeline_start_ns=time.perf_counter_ns(),
        )
        stage1 = await self._run_stage1_parallel_async(ctx)
        return await asyncio.to_thread(self._finalize_from_stage1, ctx, stage1)

    def run_swarm_cycle(
        self,
        *,
        trigger_reason: str = "Manual Swarm Dispatch Cycle",
        force_fallback: bool = False,
        use_cache: bool = True,
    ) -> SwarmCycleResponse:
        """Execute Stage 1 concurrently (Sentinel/Inventory/Fleet) then Router & Coordinator."""
        state_hash = self._compute_state_hash(trigger_reason, force_fallback)
        if use_cache:
            cached_hit = self._get_cached_cycle(state_hash)
            if cached_hit is not None:
                return cached_hit

        ctx = _CycleContext(
            state_hash=state_hash,
            trigger_reason=trigger_reason,
            force_fallback=force_fallback,
            use_cache=use_cache,
            pipeline_start_ns=time.perf_counter_ns(),
        )
        stage1 = self._run_stage1_parallel(ctx)
        return self._finalize_from_stage1(ctx, stage1)
