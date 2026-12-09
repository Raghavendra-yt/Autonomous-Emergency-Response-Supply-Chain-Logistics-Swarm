"""5-Agent Collaborative Swarm Orchestrator for AegisSwarm."""

from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from backend.agents.fallback_solvers import (
    solve_coordinator_fallback,
    solve_fleet_fallback,
    solve_inventory_fallback,
    solve_routing_fallback,
    solve_sentinel_fallback,
)
from backend.agents.gemini_runner import GeminiAgentRunner
from backend.agents.schemas import (
    AgentTraceStep,
    AllocationItem,
    CoordinatorOutput,
    FleetOutput,
    InventoryOutput,
    RoutingOutput,
    SentinelOutput,
    SwarmCycleResponse,
)
from backend.agents.tools import SwarmToolSuite
from backend.config import Settings, get_settings
from backend.engine.models import (
    DispatchApprovalStatus,
    DispatchOrder,
    RoadStatus,
    RouteOption,
    SupplyBundle,
    VehicleStatus,
)
from backend.engine.simulator import SimulationEngine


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

    def _sanitize_inventory_output(self, inv: InventoryOutput) -> InventoryOutput:
        """Clamp LLM allocations so cumulative depot withdrawals never exceed stock."""
        snap = self.engine.get_snapshot()
        virtual_stock = {d.id: d.inventory.as_dict() for d in snap.depots}
        depot_names = {d.id: d.name for d in snap.depots}
        camp_names = {c.id: c.name for c in snap.camps}

        clean_allocations: list[AllocationItem] = []
        camp_depots: dict[str, set[str]] = {}

        for alloc in inv.allocations:
            if alloc.depot_id not in virtual_stock or alloc.camp_id not in camp_names:
                continue
            stock = virtual_stock[alloc.depot_id]
            water = min(max(0, alloc.water_liters), stock["water_liters"])
            trauma = min(max(0, alloc.trauma_kits), stock["trauma_kits"])
            food = min(max(0, alloc.food_rations), stock["food_rations"])
            gens = min(max(0, alloc.portable_generators), stock["portable_generators"])

            if water + trauma + food + gens == 0:
                continue

            stock["water_liters"] -= water
            stock["trauma_kits"] -= trauma
            stock["food_rations"] -= food
            stock["portable_generators"] -= gens

            bundle = SupplyBundle(
                water_liters=water,
                trauma_kits=trauma,
                food_rations=food,
                portable_generators=gens,
            )
            camp_depots.setdefault(alloc.camp_id, set()).add(alloc.depot_id)
            clean_allocations.append(
                AllocationItem(
                    camp_id=alloc.camp_id,
                    camp_name=camp_names[alloc.camp_id],
                    depot_id=alloc.depot_id,
                    depot_name=depot_names[alloc.depot_id],
                    water_liters=water,
                    trauma_kits=trauma,
                    food_rations=food,
                    portable_generators=gens,
                    estimated_weight_kg=bundle.total_weight_kg(),
                    priority_reason=alloc.priority_reason,
                )
            )

        if not clean_allocations:
            return solve_inventory_fallback(self.engine)

        split_camps = [cid for cid, depots in camp_depots.items() if len(depots) > 1]
        return InventoryOutput(
            allocations=clean_allocations,
            shortfalls=inv.shortfalls,
            split_fulfillment_required=len(split_camps) > 0,
            split_camps=split_camps,
            rationale=inv.rationale,
        )

    def _sanitize_routing_output(
        self,
        routing: RoutingOutput,
        sentinel: SentinelOutput,
        inventory: InventoryOutput,
        fleet: FleetOutput,
    ) -> RoutingOutput:
        """Guarantee every planned route uses valid graph coordinates and zero BLOCKED edges."""
        snap = self.engine.get_snapshot()
        graph = self.engine.get_graph()
        blocked_ids = {e.id for e in snap.edges if e.status == RoadStatus.BLOCKED}
        camp_map = {c.id: c for c in snap.camps}
        depot_map = {d.id: d for d in snap.depots}
        vehicle_map = {v.id: v for v in snap.vehicles}

        if not routing.route_plans:
            return solve_routing_fallback(self.engine, sentinel, inventory, fleet)

        valid_plans = []
        for plan in routing.route_plans:
            veh = vehicle_map.get(plan.vehicle_id)
            camp = camp_map.get(plan.camp_id)
            depot = depot_map.get(plan.depot_id)
            if veh is None or camp is None or depot is None:
                continue

            start_node = (
                veh.current_node_id
                if veh.status == VehicleStatus.REROUTING
                else depot.node_id
            )
            primary, backup = graph.find_primary_and_backup_routes(
                start_node=start_node,
                end_node=camp.node_id,
                weather_severity=sentinel.weather_severity_score,
            )
            if primary is None:
                continue
            if set(primary.edge_ids) & blocked_ids:
                continue

            plan.primary_route = plan.primary_route.model_copy(
                update={
                    "node_ids": primary.node_ids,
                    "edge_ids": primary.edge_ids,
                    "coordinates": primary.coordinates,
                    "distance_km": primary.distance_km,
                    "eta_minutes": primary.eta_minutes,
                    "route_risk_score": primary.route_risk_score,
                    "uses_flooded_segments": primary.uses_flooded_segments,
                }
            )
            if backup is not None:
                plan.backup_route = plan.primary_route.model_copy(
                    update={
                        "node_ids": backup.node_ids,
                        "edge_ids": backup.edge_ids,
                        "coordinates": backup.coordinates,
                        "distance_km": backup.distance_km,
                        "eta_minutes": backup.eta_minutes,
                        "route_risk_score": backup.route_risk_score,
                        "uses_flooded_segments": backup.uses_flooded_segments,
                    }
                )
            plan.avoided_hazards = primary.avoided_hazards
            valid_plans.append(plan)

        if not valid_plans:
            return solve_routing_fallback(self.engine, sentinel, inventory, fleet)

        routing.route_plans = valid_plans
        routing.primary_route = valid_plans[0].primary_route
        routing.backup_route = valid_plans[0].backup_route
        return routing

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
        now_iso = datetime.now(timezone.utc).isoformat()

        orders: list[DispatchOrder] = []
        for idx, dec in enumerate(coordinator.dispatches, start=1):
            depot = depot_map.get(dec.depot_id)
            camp = camp_map.get(dec.camp_id)
            if depot is None or camp is None:
                continue

            plan = plan_by_vehicle.get(dec.vehicle_id)
            if plan is not None:
                primary_route = RouteOption(
                    node_ids=plan.primary_route.node_ids,
                    edge_ids=plan.primary_route.edge_ids,
                    coordinates=plan.primary_route.coordinates,
                    distance_km=plan.primary_route.distance_km,
                    eta_minutes=plan.primary_route.eta_minutes,
                    route_risk_score=plan.primary_route.route_risk_score,
                    uses_flooded_segments=plan.primary_route.uses_flooded_segments,
                    avoided_hazards=plan.avoided_hazards,
                )
                backup_route = (
                    RouteOption(
                        node_ids=plan.backup_route.node_ids,
                        edge_ids=plan.backup_route.edge_ids,
                        coordinates=plan.backup_route.coordinates,
                        distance_km=plan.backup_route.distance_km,
                        eta_minutes=plan.backup_route.eta_minutes,
                        route_risk_score=plan.backup_route.route_risk_score,
                        uses_flooded_segments=plan.backup_route.uses_flooded_segments,
                        avoided_hazards=plan.avoided_hazards,
                    )
                    if plan.backup_route
                    else None
                )
            else:
                p_opt, b_opt = graph.find_primary_and_backup_routes(
                    depot.node_id,
                    camp.node_id,
                    weather_severity=snap.weather.severity_score,
                )
                if p_opt is None:
                    continue
                primary_route, backup_route = p_opt, b_opt

            risk = round(primary_route.route_risk_score, 2)
            requires_approval = risk > 7.0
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
                    alternatives_rejected=dec.alternatives_rejected,
                    rationale=dec.rationale,
                    created_at=now_iso,
                )
            )
        return orders

    def run_swarm_cycle(
        self,
        *,
        trigger_reason: str = "Manual Swarm Dispatch Cycle",
        force_fallback: bool = False,
    ) -> SwarmCycleResponse:
        """Execute all 5 swarm agents sequentially, validate constraints, and update state."""
        pipeline_start_ns = time.perf_counter_ns()
        traces: list[AgentTraceStep] = []
        modes_seen: set[str] = set()

        # ------------------------------------------------------------------
        # Agent 1: Weather & Hazard Sentinel Agent (gemini-2.5-flash)
        # ------------------------------------------------------------------
        sentinel_tools_log: list[str] = []
        sentinel_tools = self.tool_suite.build_sentinel_tools(sentinel_tools_log)
        sentinel_out, sentinel_mode, sentinel_ms = self.runner.run_structured_agent(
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
            tools=sentinel_tools,
            output_schema=SentinelOutput,
            fallback_fn=lambda: solve_sentinel_fallback(self.engine),
            force_fallback=force_fallback,
        )
        modes_seen.add(sentinel_mode)
        traces.append(
            AgentTraceStep(
                step_index=1,
                agent_name="Weather & Hazard Sentinel",
                role="Sentinel",
                model_used=self.runner.last_model_used or self.settings.gemini_flash_model,
                execution_mode=sentinel_mode,  # type: ignore[arg-type]
                inspection_mode=(
                    "llm_function_calling"
                    if sentinel_mode == "gemini"
                    else "deterministic_engine_read"
                ),
                latency_ms=sentinel_ms,
                tools_called=list(dict.fromkeys(sentinel_tools_log)) if sentinel_mode == "gemini" else [],
                engine_reads=(
                    ["engine.weather", "engine.edges"] if sentinel_mode == "fallback" else []
                ),
                decision_badges=[
                    f"Weather {sentinel_out.weather_severity_score}/10",
                    f"{len(sentinel_out.blocked_edge_ids)} Blocked",
                    f"{len(sentinel_out.flooded_edge_ids)} Flooded",
                ],
                rationale=sentinel_out.advisory_summary,
                structured_output=sentinel_out.model_dump(),
            )
        )

        # ------------------------------------------------------------------
        # Agent 2: Inventory & Supplier Matcher Agent
        # ------------------------------------------------------------------
        inv_tools_log: list[str] = []
        inv_tools = self.tool_suite.build_inventory_tools(inv_tools_log)
        raw_inv_out, inv_mode, inv_ms = self.runner.run_structured_agent(
            model_name=self.settings.gemini_flash_model,
            system_instruction=(
                "You are the Inventory & Supplier Matcher Agent in AegisSwarm. "
                "Query live depot stock and camp demands. Prioritize CRITICAL camps first, "
                "never allocate more than available depot stock, and use multi-depot split fulfillment if needed."
            ),
            user_prompt=(
                f"Sentinel Hazard Summary: {sentinel_out.advisory_summary}\n"
                "Match regional depot stock against unfulfilled camp demands."
            ),
            tools=inv_tools,
            output_schema=InventoryOutput,
            fallback_fn=lambda: solve_inventory_fallback(self.engine),
            force_fallback=force_fallback,
        )
        inv_out = self._sanitize_inventory_output(raw_inv_out)
        modes_seen.add(inv_mode)
        traces.append(
            AgentTraceStep(
                step_index=2,
                agent_name="Inventory & Supplier Matcher",
                role="Inventory",
                model_used=self.runner.last_model_used or self.settings.gemini_flash_model,
                execution_mode=inv_mode,  # type: ignore[arg-type]
                inspection_mode=(
                    "llm_function_calling"
                    if inv_mode == "gemini"
                    else "deterministic_engine_read"
                ),
                latency_ms=inv_ms,
                tools_called=list(dict.fromkeys(inv_tools_log)) if inv_mode == "gemini" else [],
                engine_reads=(
                    ["engine.depots", "engine.camps", "engine.graph"]
                    if inv_mode == "fallback"
                    else []
                ),
                decision_badges=[
                    f"{len(inv_out.allocations)} Allocations",
                    "Split Fulfillment" if inv_out.split_fulfillment_required else "Single-Depot Match",
                    f"{len(inv_out.shortfalls)} Shortfalls",
                ],
                rationale=inv_out.rationale,
                structured_output=inv_out.model_dump(),
            )
        )

        # ------------------------------------------------------------------
        # Agent 3: Fleet & Telemetry Tracker Agent
        # ------------------------------------------------------------------
        fleet_tools_log: list[str] = []
        fleet_tools = self.tool_suite.build_fleet_tools(fleet_tools_log)
        fleet_out, fleet_mode, fleet_ms = self.runner.run_structured_agent(
            model_name=self.settings.gemini_flash_model,
            system_instruction=(
                "You are the Fleet & Telemetry Tracker Agent in AegisSwarm. "
                "Inspect live vehicle status, payload capacities, fuel ranges, and depot locations, "
                "then rank vehicles TRK-01..TRK-06 by readiness."
            ),
            user_prompt=(
                f"Planned Inventory Allocations:\n{json.dumps([a.model_dump() for a in inv_out.allocations])}\n"
                "Evaluate fleet readiness and rank trucks."
            ),
            tools=fleet_tools,
            output_schema=FleetOutput,
            fallback_fn=lambda: solve_fleet_fallback(self.engine, inv_out),
            force_fallback=force_fallback,
        )
        modes_seen.add(fleet_mode)
        traces.append(
            AgentTraceStep(
                step_index=3,
                agent_name="Fleet & Telemetry Tracker",
                role="Fleet",
                model_used=self.runner.last_model_used or self.settings.gemini_flash_model,
                execution_mode=fleet_mode,  # type: ignore[arg-type]
                inspection_mode=(
                    "llm_function_calling"
                    if fleet_mode == "gemini"
                    else "deterministic_engine_read"
                ),
                latency_ms=fleet_ms,
                tools_called=list(dict.fromkeys(fleet_tools_log)) if fleet_mode == "gemini" else [],
                engine_reads=(
                    ["engine.vehicles", "engine.depots"] if fleet_mode == "fallback" else []
                ),
                decision_badges=[
                    f"{fleet_out.available_count} Actionable Trucks",
                    f"{fleet_out.rerouting_count} Rerouting",
                    f"Top: {fleet_out.ranked_vehicles[0].vehicle_id}" if fleet_out.ranked_vehicles else "No Fleet",
                ],
                rationale=fleet_out.rationale,
                structured_output=fleet_out.model_dump(),
            )
        )

        # ------------------------------------------------------------------
        # Agent 4: Safe Route & Risk Optimizer Agent
        # ------------------------------------------------------------------
        route_tools_log: list[str] = []
        route_tools = self.tool_suite.build_routing_tools(route_tools_log)
        raw_route_out, route_mode, route_ms = self.runner.run_structured_agent(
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
                "Compute safe primary and backup route plans for rerouting and ready trucks."
            ),
            tools=route_tools,
            output_schema=RoutingOutput,
            fallback_fn=lambda: solve_routing_fallback(self.engine, sentinel_out, inv_out, fleet_out),
            force_fallback=force_fallback,
        )
        route_out = self._sanitize_routing_output(raw_route_out, sentinel_out, inv_out, fleet_out)
        modes_seen.add(route_mode)
        traces.append(
            AgentTraceStep(
                step_index=4,
                agent_name="Safe Route & Risk Optimizer",
                role="Router",
                model_used=self.runner.last_model_used or self.settings.gemini_flash_model,
                execution_mode=route_mode,  # type: ignore[arg-type]
                inspection_mode=(
                    "llm_function_calling"
                    if route_mode == "gemini"
                    else "deterministic_engine_read"
                ),
                latency_ms=route_ms,
                tools_called=list(dict.fromkeys(route_tools_log)) if route_mode == "gemini" else [],
                engine_reads=(
                    ["engine.graph.find_primary_and_backup_routes", "engine.edges"]
                    if route_mode == "fallback"
                    else []
                ),
                decision_badges=[
                    f"{len(route_out.route_plans)} Safe Paths",
                    f"Top Risk {route_out.primary_route.route_risk_score}/10",
                    f"{len(route_out.avoided_hazards)} Hazards Avoided",
                ],
                rationale=route_out.rationale,
                structured_output=route_out.model_dump(),
            )
        )

        # ------------------------------------------------------------------
        # Agent 5: Swarm Coordinator & Dispatcher Agent
        # ------------------------------------------------------------------
        coord_tools_log: list[str] = []
        coord_tools = self.tool_suite.build_coordinator_tools(coord_tools_log)
        elapsed_so_far_ms = max(1, int((time.perf_counter_ns() - pipeline_start_ns) / 1_000_000))

        coord_out, coord_mode, coord_ms = self.runner.run_structured_agent(
            model_name=self.settings.gemini_pro_model,
            system_instruction=(
                "You are the Swarm Coordinator & Dispatcher Agent for AegisSwarm. "
                "Synthesize outputs from Sentinel, Inventory, Fleet, and Router agents. Resolve conflicts "
                "in favor of CRITICAL camps, validate constraints using tools, explain why chosen routes and "
                "depots beat rejected alternatives, and flag any dispatch with route_risk_score > 7 as REQUIRES_HUMAN_APPROVAL."
            ),
            user_prompt=(
                f"Trigger: {trigger_reason}\n"
                f"Sentinel: {sentinel_out.model_dump_json()}\n"
                f"Inventory: {inv_out.model_dump_json()}\n"
                f"Fleet: {fleet_out.model_dump_json()}\n"
                f"Routing: {route_out.model_dump_json()}\n"
                "Produce final conflict-free Dispatch decisions and transparent Decision Rationale."
            ),
            tools=coord_tools,
            output_schema=CoordinatorOutput,
            fallback_fn=lambda: solve_coordinator_fallback(
                self.engine,
                sentinel_out,
                inv_out,
                fleet_out,
                route_out,
                latency_ms=elapsed_so_far_ms,
            ),
            force_fallback=force_fallback,
        )
        modes_seen.add(coord_mode)

        # Materialize & apply validated dispatches to simulation engine
        dispatch_orders = self._build_dispatch_orders(coord_out, route_out)
        if not dispatch_orders and route_out.route_plans:
            # Ensure deterministic fallback orders apply if LLM coordinator returned invalid IDs
            fallback_coord = solve_coordinator_fallback(
                self.engine,
                sentinel_out,
                inv_out,
                fleet_out,
                route_out,
                latency_ms=elapsed_so_far_ms,
            )
            dispatch_orders = self._build_dispatch_orders(fallback_coord, route_out)
            coord_out = fallback_coord

        total_latency_ms = max(1, int((time.perf_counter_ns() - pipeline_start_ns) / 1_000_000))
        applied_orders = self.engine.apply_dispatch_plan(dispatch_orders, total_latency_ms)

        review_count = sum(1 for o in applied_orders if o.requires_human_approval)
        traces.append(
            AgentTraceStep(
                step_index=5,
                agent_name="Swarm Coordinator & Dispatcher",
                role="Coordinator",
                model_used=self.runner.last_model_used or self.settings.gemini_pro_model,
                execution_mode=coord_mode,  # type: ignore[arg-type]
                inspection_mode=(
                    "llm_function_calling"
                    if coord_mode == "gemini"
                    else "deterministic_engine_read"
                ),
                latency_ms=coord_ms,
                tools_called=list(dict.fromkeys(coord_tools_log)) if coord_mode == "gemini" else [],
                engine_reads=(
                    ["engine.snapshot", "engine.validate_dispatch_constraints"]
                    if coord_mode == "fallback"
                    else []
                ),
                decision_badges=[
                    f"{len(applied_orders)} Dispatches",
                    f"{review_count} Human Review" if review_count else "All Auto-Cleared",
                    f"{total_latency_ms} ms Total",
                ],
                rationale=coord_out.decision_rationale,
                structured_output=coord_out.model_dump(),
            )
        )

        overall_mode: Any
        if modes_seen == {"gemini"}:
            overall_mode = "gemini"
        elif modes_seen == {"fallback"}:
            overall_mode = "fallback"
        else:
            overall_mode = "hybrid"

        return SwarmCycleResponse(
            swarm_id=f"SWARM-{uuid.uuid4().hex[:8].upper()}",
            timestamp=datetime.now(timezone.utc).isoformat(),
            trigger_reason=trigger_reason,
            execution_mode=overall_mode,
            total_latency_ms=total_latency_ms,
            agent_traces=traces,
            dispatches=applied_orders,
            coordinator_rationale=coord_out.decision_rationale,
            snapshot=self.engine.get_snapshot(),
        )
