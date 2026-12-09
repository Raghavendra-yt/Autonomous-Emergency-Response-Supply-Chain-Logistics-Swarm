"""5-Agent Collaborative Swarm Orchestrator for AegisSwarm."""

from __future__ import annotations

import asyncio
import hashlib
import json
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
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
from backend.agents.schemas import (
    AgentTraceStep,
    AllocationItem,
    CoordinatorOutput,
    FleetOutput,
    InventoryOutput,
    NegotiationEvent,
    ProcurementPlanItem,
    RevisionRequest,
    RoutingOutput,
    SentinelOutput,
    SwarmCycleResponse,
)
from backend.agents.tools import SwarmToolSuite
from backend.config import Settings, get_settings
from backend.engine.models import (
    DispatchApprovalStatus,
    DispatchOrder,
    ProcurementOrder,
    ProcurementStatus,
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

        # Sanitize any LLM-proposed procurement orders against live supplier stock
        sup_stock = {s.id: s.catalogue.as_dict() for s in snap.suppliers}
        sup_names = {s.id: s.name for s in snap.suppliers}
        valid_dests = {d.id: (d.name, "DEPOT") for d in snap.depots}
        valid_dests.update({c.id: (c.name, "CAMP") for c in snap.camps})

        clean_procurements: list[ProcurementPlanItem] = []
        for p in inv.procurement_orders:
            if p.supplier_id not in sup_stock or p.destination_id not in valid_dests:
                continue
            cat = sup_stock[p.supplier_id]
            w = min(max(0, p.water_liters), cat["water_liters"])
            t = min(max(0, p.trauma_kits), cat["trauma_kits"])
            f = min(max(0, p.food_rations), cat["food_rations"])
            g = min(max(0, p.portable_generators), cat["portable_generators"])
            if w + t + f + g == 0:
                continue
            cat["water_liters"] -= w
            cat["trauma_kits"] -= t
            cat["food_rations"] -= f
            cat["portable_generators"] -= g
            dest_name, dest_type = valid_dests[p.destination_id]
            clean_procurements.append(
                ProcurementPlanItem(
                    supplier_id=p.supplier_id,
                    supplier_name=sup_names[p.supplier_id],
                    destination_id=p.destination_id,
                    destination_name=dest_name,
                    destination_type=dest_type,  # type: ignore[arg-type]
                    water_liters=w,
                    trauma_kits=t,
                    food_rations=f,
                    portable_generators=g,
                    eta_minutes=max(1.0, p.eta_minutes),
                    rationale=p.rationale,
                )
            )

        split_camps = [cid for cid, depots in camp_depots.items() if len(depots) > 1]
        return InventoryOutput(
            allocations=clean_allocations,
            shortfalls=inv.shortfalls,
            procurement_orders=clean_procurements,
            split_fulfillment_required=len(split_camps) > 0,
            split_camps=split_camps,
            rationale=inv.rationale,
        )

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
        now_iso = datetime.now(UTC).isoformat()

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
                    stock_committed=not requires_approval,
                    alternatives_rejected=dec.alternatives_rejected,
                    rationale=dec.rationale,
                    created_at=now_iso,
                )
            )
        return orders

    def _run_sentinel(
        self, trigger_reason: str, force_fallback: bool
    ) -> tuple[AgentRunResult[SentinelOutput], list[str]]:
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
        tools_log: list[str] = []
        tools = self.tool_suite.build_inventory_tools(tools_log)
        rev_note = (
            f"\nREVISION FEEDBACK FROM COORDINATOR:\n{json.dumps([r.model_dump() for r in revision_requests])}"
            if revision_requests
            else ""
        )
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
        tools_log: list[str] = []
        tools = self.tool_suite.build_fleet_tools(tools_log)
        rev_note = (
            f"\nREVISION FEEDBACK FROM COORDINATOR:\n{json.dumps([r.model_dump() for r in revision_requests])}"
            if revision_requests
            else ""
        )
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
        tools_log: list[str] = []
        tools = self.tool_suite.build_routing_tools(tools_log)
        rev_note = (
            f"\nREVISION FEEDBACK:\n{json.dumps([r.model_dump() for r in revision_requests])}"
            if revision_requests
            else ""
        )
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

    def _check_dispatch_constraints(
        self,
        dec: Any,
        depot_map: dict,
        vehicle_map: dict,
        blocked_ids: set[str],
        plan_by_vehicle: dict,
        cumulative_draw: dict[str, dict[str, int]],
        round_number: int,
    ) -> list[RevisionRequest]:
        vehicle = vehicle_map.get(dec.vehicle_id)
        if vehicle is None:
            return [
                RevisionRequest(
                    round_number=round_number,
                    target_agent="Fleet",
                    failure_type="VEHICLE_UNAVAILABLE",
                    vehicle_id=dec.vehicle_id,
                    depot_id=dec.depot_id,
                    camp_id=dec.camp_id,
                    details=f"Vehicle {dec.vehicle_id} not found or unavailable.",
                )
            ]

        reqs: list[RevisionRequest] = []
        is_reroute = (
            vehicle.status == VehicleStatus.REROUTING
            and vehicle.assigned_camp_id == dec.camp_id
            and vehicle.cargo.total_units() > 0
        )
        if not is_reroute:
            reqs.extend(
                self._check_cargo_and_stock_constraints(
                    dec, vehicle, depot_map.get(dec.depot_id), cumulative_draw, round_number
                )
            )
        route_req = self._check_route_constraints(
            dec, vehicle, plan_by_vehicle.get(vehicle.id), blocked_ids, round_number
        )
        if route_req is not None:
            reqs.append(route_req)
        return reqs

    @staticmethod
    def _check_cargo_and_stock_constraints(
        dec: Any,
        vehicle: Any,
        depot: Any,
        cumulative_draw: dict[str, dict[str, int]],
        round_number: int,
    ) -> list[RevisionRequest]:
        reqs: list[RevisionRequest] = []
        cargo = SupplyBundle(
            water_liters=max(0, dec.water_liters),
            trauma_kits=max(0, dec.trauma_kits),
            food_rations=max(0, dec.food_rations),
            portable_generators=max(0, dec.portable_generators),
        )
        weight = cargo.total_weight_kg()
        if weight > vehicle.max_payload_kg:
            reqs.append(
                RevisionRequest(
                    round_number=round_number,
                    target_agent="Inventory",
                    failure_type="PAYLOAD_OVERLOAD",
                    vehicle_id=vehicle.id,
                    depot_id=dec.depot_id,
                    camp_id=dec.camp_id,
                    max_payload_kg=vehicle.max_payload_kg,
                    details=f"{vehicle.id} overloaded ({weight} kg > {vehicle.max_payload_kg} kg max payload)",
                )
            )
        if depot is not None:
            used = cumulative_draw.setdefault(
                depot.id,
                {"water_liters": 0, "trauma_kits": 0, "food_rations": 0, "portable_generators": 0},
            )
            avail = depot.inventory.as_dict()
            over_items = [k for k, q in cargo.as_dict().items() if used[k] + q > avail[k]]
            if over_items:
                reqs.append(
                    RevisionRequest(
                        round_number=round_number,
                        target_agent="Inventory",
                        failure_type="STOCK_EXCEEDED",
                        vehicle_id=vehicle.id,
                        depot_id=depot.id,
                        camp_id=dec.camp_id,
                        details=f"Depot {depot.id} stock exceeded for {', '.join(over_items)}",
                    )
                )
            for k, q in cargo.as_dict().items():
                used[k] += q
        return reqs

    @staticmethod
    def _check_route_constraints(
        dec: Any,
        vehicle: Any,
        plan: Any,
        blocked_ids: set[str],
        round_number: int,
    ) -> RevisionRequest | None:
        if plan is None:
            return RevisionRequest(
                round_number=round_number,
                target_agent="Router",
                failure_type="NO_ROUTE",
                vehicle_id=vehicle.id,
                depot_id=dec.depot_id,
                camp_id=dec.camp_id,
                details=f"No route plan available for {vehicle.id} -> {dec.camp_id}",
            )
        if set(plan.primary_route.edge_ids) & blocked_ids:
            return RevisionRequest(
                round_number=round_number,
                target_agent="Router",
                failure_type="ROUTE_BLOCKED",
                vehicle_id=vehicle.id,
                depot_id=dec.depot_id,
                camp_id=dec.camp_id,
                details=f"Route for {vehicle.id} intersects BLOCKED edge(s)",
            )
        if plan.primary_route.distance_km > vehicle.fuel_range_km:
            return RevisionRequest(
                round_number=round_number,
                target_agent="Fleet",
                failure_type="RANGE_EXCEEDED",
                vehicle_id=vehicle.id,
                depot_id=dec.depot_id,
                camp_id=dec.camp_id,
                details=(
                    f"Route {plan.primary_route.distance_km} km exceeds {vehicle.id} range "
                    f"({vehicle.fuel_range_km} km)"
                ),
            )
        return None

    def _validate_coordinator_draft(
        self,
        coord_out: CoordinatorOutput,
        route_out: RoutingOutput,
        round_number: int,
    ) -> list[RevisionRequest]:
        """Validate every drafted dispatch against stock, payload, range, and blocked roads."""
        snap = self.engine.get_snapshot()
        depot_map = {d.id: d for d in snap.depots}
        vehicle_map = {v.id: v for v in snap.vehicles}
        blocked_ids = {e.id for e in snap.edges if e.status == RoadStatus.BLOCKED}
        plan_by_vehicle = {p.vehicle_id: p for p in route_out.route_plans}
        cumulative_draw: dict[str, dict[str, int]] = {}
        requests: list[RevisionRequest] = []
        for dec in coord_out.dispatches:
            requests.extend(
                self._check_dispatch_constraints(
                    dec, depot_map, vehicle_map, blocked_ids, plan_by_vehicle, cumulative_draw, round_number
                )
            )
        return requests

    def _get_cached_cycle(self, state_hash: str) -> SwarmCycleResponse | None:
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
        ttl = self.settings.swarm_cache_ttl_seconds
        if ttl <= 0:
            return
        now_mono = time.monotonic()
        with self._cache_lock:
            expired = [k for k, (ts, _) in self._response_cache.items() if now_mono - ts > ttl]
            for k in expired:
                self._response_cache.pop(k, None)
            if len(self._response_cache) >= 64:
                oldest_key = min(self._response_cache.items(), key=lambda item: item[1][0])[0]
                self._response_cache.pop(oldest_key, None)
            self._response_cache[state_hash] = (now_mono, response.model_copy(deep=True))

    def _run_stage1_parallel(
        self, trigger_reason: str, force_fallback: bool
    ) -> tuple[Any, ...]:
        start_ns = time.perf_counter_ns()
        with ThreadPoolExecutor(max_workers=3) as pool:
            fut_s = pool.submit(self._run_sentinel, trigger_reason, force_fallback)
            fut_i = pool.submit(self._run_inventory, trigger_reason, force_fallback)
            fut_f = pool.submit(self._run_fleet, trigger_reason, force_fallback)
            sentinel_res, sentinel_tools = fut_s.result()
            inv_res, inv_tools = fut_i.result()
            fleet_res, fleet_tools = fut_f.result()
        parallel_ms = max(1, int((time.perf_counter_ns() - start_ns) / 1_000_000))
        return (
            sentinel_res,
            sentinel_tools,
            inv_res,
            inv_tools,
            fleet_res,
            fleet_tools,
            parallel_ms,
        )

    def _draft_coordinator(
        self,
        trigger_reason: str,
        force_fallback: bool,
        pipeline_start_ns: int,
        sentinel_out: SentinelOutput,
        inv_out: InventoryOutput,
        fleet_out: FleetOutput,
        route_out: RoutingOutput,
        coord_tools: list[Any],
    ) -> AgentRunResult[CoordinatorOutput]:
        elapsed_ms = max(1, int((time.perf_counter_ns() - pipeline_start_ns) / 1_000_000))
        return self.runner.run_structured_agent_detailed(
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
                self.engine, sentinel_out, inv_out, fleet_out, route_out, latency_ms=elapsed_ms
            ),
            force_fallback=force_fallback,
        )

    @staticmethod
    def _format_revision_resolution(req: RevisionRequest) -> str:
        if req.target_agent == "Inventory" and req.failure_type == "PAYLOAD_OVERLOAD":
            return (
                f"Inventory scaled {req.depot_id}->{req.camp_id} bundle within "
                f"{req.max_payload_kg} kg payload cap."
            )
        if req.target_agent == "Inventory":
            return f"Inventory clamped {req.depot_id} allocation strictly to available depot stock."
        if req.target_agent == "Fleet":
            return f"Fleet promoted alternate feasible truck replacing {req.vehicle_id}."
        return f"Router recomputed hazard-free corridor for {req.vehicle_id}."

    @staticmethod
    def _make_trace_step(
        step_index: int,
        agent_name: str,
        role: str,
        res: AgentRunResult[Any],
        tools_log: list[str],
        engine_reads: list[str],
        decision_badges: list[str],
        rationale: str,
        structured_output: dict[str, Any],
    ) -> AgentTraceStep:
        is_gemini = res.execution_mode == "gemini"
        return AgentTraceStep(
            step_index=step_index,
            agent_name=agent_name,
            role=role,
            model_used=res.model_used,
            execution_mode=res.execution_mode,  # type: ignore[arg-type]
            inspection_mode="llm_function_calling" if is_gemini else "deterministic_engine_read",
            fallback_reason=res.fallback_reason,
            latency_ms=res.latency_ms,
            tools_called=list(dict.fromkeys(tools_log)) if is_gemini else [],
            engine_reads=[] if is_gemini else engine_reads,
            decision_badges=decision_badges,
            rationale=rationale,
            structured_output=structured_output,
        )

    def _run_negotiation_rounds(
        self,
        trigger_reason: str,
        force_fallback: bool,
        pipeline_start_ns: int,
        sentinel_out: SentinelOutput,
        inv_res: AgentRunResult[InventoryOutput],
        inv_tools_log: list[str],
        fleet_res: AgentRunResult[FleetOutput],
        fleet_tools_log: list[str],
        route_res: AgentRunResult[RoutingOutput],
        route_tools_log: list[str],
        coord_tools: list[Any],
        modes_seen: set[str],
    ) -> tuple[Any, ...]:
        inv_out = self._sanitize_inventory_output(inv_res.output)
        fleet_out = fleet_res.output
        route_out = self._sanitize_routing_output(route_res.output, sentinel_out, inv_out, fleet_out)

        coord_res = self._draft_coordinator(
            trigger_reason, force_fallback, pipeline_start_ns, sentinel_out, inv_out, fleet_out, route_out, coord_tools
        )
        coord_out = coord_res.output
        modes_seen.add(coord_res.execution_mode)

        negotiation_log: list[NegotiationEvent] = []
        negotiation_conflicts: list[str] = []
        accumulated_revisions: list[RevisionRequest] = []

        for round_num in range(1, 3):
            reqs = self._validate_coordinator_draft(coord_out, route_out, round_number=round_num)
            if not reqs:
                break
            accumulated_revisions.extend(reqs)
            targets = {r.target_agent for r in reqs}

            if "Inventory" in targets:
                inv_res, inv_tools_log = self._run_inventory(
                    trigger_reason, force_fallback, revision_requests=accumulated_revisions
                )
                inv_out = self._sanitize_inventory_output(inv_res.output)
                modes_seen.add(inv_res.execution_mode)
            if "Fleet" in targets:
                fleet_res, fleet_tools_log = self._run_fleet(
                    trigger_reason, force_fallback, inventory_output=inv_out, revision_requests=accumulated_revisions
                )
                fleet_out = fleet_res.output
                modes_seen.add(fleet_res.execution_mode)
            if targets & {"Router", "Inventory", "Fleet"}:
                route_res, route_tools_log = self._run_routing(
                    sentinel_out, inv_out, fleet_out, force_fallback, revision_requests=accumulated_revisions
                )
                route_out = self._sanitize_routing_output(route_res.output, sentinel_out, inv_out, fleet_out)
                modes_seen.add(route_res.execution_mode)

            for req in reqs:
                res_text = self._format_revision_resolution(req)
                negotiation_log.append(
                    NegotiationEvent(
                        round_number=round_num,
                        from_agent="Coordinator",
                        to_agent=req.target_agent,
                        issue_summary=req.details,
                        resolution_summary=res_text,
                    )
                )
                negotiation_conflicts.append(
                    f"[Round {round_num}] Coordinator -> {req.target_agent}: {req.details} -> {res_text}"
                )

            coord_res = self._draft_coordinator(
                trigger_reason, force_fallback, pipeline_start_ns, sentinel_out, inv_out, fleet_out, route_out, coord_tools
            )
            coord_out = coord_res.output
            modes_seen.add(coord_res.execution_mode)

        coord_out.conflicts_resolved = list(
            dict.fromkeys(list(coord_out.conflicts_resolved) + negotiation_conflicts)
        )
        return (
            inv_res,
            inv_out,
            inv_tools_log,
            fleet_res,
            fleet_out,
            fleet_tools_log,
            route_res,
            route_out,
            route_tools_log,
            coord_res,
            coord_out,
            negotiation_log,
            negotiation_conflicts,
        )

    async def _run_stage1_parallel_async(
        self, trigger_reason: str, force_fallback: bool
    ) -> tuple[Any, ...]:
        """Run Sentinel, Inventory, and Fleet concurrently via asyncio.gather."""
        start_ns = time.perf_counter_ns()
        (
            (sentinel_res, sentinel_tools),
            (inv_res, inv_tools),
            (fleet_res, fleet_tools),
        ) = await asyncio.gather(
            asyncio.to_thread(self._run_sentinel, trigger_reason, force_fallback),
            asyncio.to_thread(self._run_inventory, trigger_reason, force_fallback),
            asyncio.to_thread(self._run_fleet, trigger_reason, force_fallback),
        )
        parallel_ms = max(1, int((time.perf_counter_ns() - start_ns) / 1_000_000))
        return (
            sentinel_res,
            sentinel_tools,
            inv_res,
            inv_tools,
            fleet_res,
            fleet_tools,
            parallel_ms,
        )

    def _finalize_from_stage1(
        self,
        *,
        state_hash: str,
        trigger_reason: str,
        force_fallback: bool,
        use_cache: bool,
        pipeline_start_ns: int,
        stage1_results: tuple[Any, ...],
    ) -> SwarmCycleResponse:
        (
            sentinel_res,
            sentinel_tools_log,
            inv_res,
            inv_tools_log,
            fleet_res,
            fleet_tools_log,
            parallel_stage_ms,
        ) = stage1_results
        sentinel_out = sentinel_res.output
        inv_init_out = self._sanitize_inventory_output(inv_res.output)
        route_res, route_tools_log = self._run_routing(
            sentinel_out, inv_init_out, fleet_res.output, force_fallback
        )

        modes_seen: set[str] = {
            sentinel_res.execution_mode,
            inv_res.execution_mode,
            fleet_res.execution_mode,
            route_res.execution_mode,
        }
        coord_tools_log: list[str] = []
        coord_tools = self.tool_suite.build_coordinator_tools(coord_tools_log)

        (
            inv_res,
            inv_out,
            inv_tools_log,
            fleet_res,
            fleet_out,
            fleet_tools_log,
            route_res,
            route_out,
            route_tools_log,
            coord_res,
            coord_out,
            negotiation_log,
            negotiation_conflicts,
        ) = self._run_negotiation_rounds(
            trigger_reason,
            force_fallback,
            pipeline_start_ns,
            sentinel_out,
            inv_res,
            inv_tools_log,
            fleet_res,
            fleet_tools_log,
            route_res,
            route_tools_log,
            coord_tools,
            modes_seen,
        )

        placed_procurements = self._apply_procurement_plans(inv_out)
        dispatch_orders = self._build_dispatch_orders(coord_out, route_out)
        if not dispatch_orders and route_out.route_plans:
            elapsed_ms = max(1, int((time.perf_counter_ns() - pipeline_start_ns) / 1_000_000))
            coord_out = solve_coordinator_fallback(
                self.engine, sentinel_out, inv_out, fleet_out, route_out, latency_ms=elapsed_ms
            )
            coord_out.conflicts_resolved = list(
                dict.fromkeys(list(coord_out.conflicts_resolved) + negotiation_conflicts)
            )
            dispatch_orders = self._build_dispatch_orders(coord_out, route_out)

        total_latency_ms = max(1, int((time.perf_counter_ns() - pipeline_start_ns) / 1_000_000))
        applied_orders = self.engine.apply_dispatch_plan(dispatch_orders, total_latency_ms)
        review_count = sum(1 for o in applied_orders if o.requires_human_approval)

        traces = [
            self._make_trace_step(
                1,
                "Weather & Hazard Sentinel",
                "Sentinel",
                sentinel_res,
                sentinel_tools_log,
                ["engine.weather", "engine.edges"],
                [
                    f"Weather {sentinel_out.weather_severity_score}/10",
                    f"{len(sentinel_out.blocked_edge_ids)} Blocked",
                    f"{len(sentinel_out.flooded_edge_ids)} Flooded",
                ],
                sentinel_out.advisory_summary,
                sentinel_out.model_dump(),
            ),
            self._make_trace_step(
                2,
                "Inventory & Supplier Matcher",
                "Inventory",
                inv_res,
                inv_tools_log,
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
            ),
            self._make_trace_step(
                3,
                "Fleet & Telemetry Tracker",
                "Fleet",
                fleet_res,
                fleet_tools_log,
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
            ),
            self._make_trace_step(
                4,
                "Safe Route & Risk Optimizer",
                "Router",
                route_res,
                route_tools_log,
                ["engine.graph.find_primary_and_backup_routes", "engine.edges"],
                [
                    f"{len(route_out.route_plans)} Safe Paths",
                    f"Top Risk {route_out.primary_route.route_risk_score}/10",
                    f"{len(route_out.avoided_hazards)} Hazards Avoided",
                ],
                route_out.rationale,
                route_out.model_dump(),
            ),
            self._make_trace_step(
                5,
                "Swarm Coordinator & Dispatcher",
                "Coordinator",
                coord_res,
                coord_tools_log,
                ["engine.snapshot", "engine.validate_dispatch_constraints"],
                [
                    f"{len(applied_orders)} Dispatches",
                    f"{len(negotiation_log)} Negotiations"
                    if negotiation_log
                    else "0 Conflicts",
                    f"{review_count} Human Review"
                    if review_count
                    else "All Auto-Cleared",
                    f"{total_latency_ms} ms Total",
                ],
                coord_out.decision_rationale,
                coord_out.model_dump(),
            ),
        ]

        overall_mode: Any = (
            "gemini"
            if modes_seen == {"gemini"}
            else ("fallback" if modes_seen == {"fallback"} else "hybrid")
        )
        response = SwarmCycleResponse(
            swarm_id=f"SWARM-{uuid.uuid4().hex[:8].upper()}",
            timestamp=datetime.now(UTC).isoformat(),
            trigger_reason=trigger_reason,
            execution_mode=overall_mode,
            total_latency_ms=total_latency_ms,
            parallel_stage_ms=parallel_stage_ms,
            cache_hit=False,
            agent_traces=traces,
            negotiation_log=negotiation_log,
            dispatches=applied_orders,
            coordinator_rationale=coord_out.decision_rationale,
            snapshot=self.engine.get_snapshot(),
        )
        if use_cache:
            self._store_cached_cycle(state_hash, response)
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

        pipeline_start_ns = time.perf_counter_ns()
        stage1_results = await self._run_stage1_parallel_async(
            trigger_reason, force_fallback
        )
        return await asyncio.to_thread(
            self._finalize_from_stage1,
            state_hash=state_hash,
            trigger_reason=trigger_reason,
            force_fallback=force_fallback,
            use_cache=use_cache,
            pipeline_start_ns=pipeline_start_ns,
            stage1_results=stage1_results,
        )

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

        pipeline_start_ns = time.perf_counter_ns()
        stage1_results = self._run_stage1_parallel(trigger_reason, force_fallback)
        return self._finalize_from_stage1(
            state_hash=state_hash,
            trigger_reason=trigger_reason,
            force_fallback=force_fallback,
            use_cache=use_cache,
            pipeline_start_ns=pipeline_start_ns,
            stage1_results=stage1_results,
        )
