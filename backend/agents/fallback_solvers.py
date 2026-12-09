"""Deterministic constraint-based fallback solvers for all 5 swarm agents."""

from __future__ import annotations

from dataclasses import dataclass

from backend.agents.schemas import (
    AllocationItem,
    CoordinatorDispatchDecision,
    CoordinatorOutput,
    DispatchRoutePlan,
    FleetOutput,
    HazardZone,
    InventoryOutput,
    ProcurementPlanItem,
    RevisionRequest,
    RoutePlanSummary,
    RoutingOutput,
    SentinelOutput,
    ShortfallItem,
    VehicleReadiness,
)
from backend.engine.constants import (
    DEFAULT_TRUCK_PAYLOAD_CAP_KG,
    FLOOD_WATCH_RISK_THRESHOLD,
    HUMAN_APPROVAL_RISK_THRESHOLD,
    PAYLOAD_SAFETY_MARGIN,
    PAYLOAD_SCALE_SAFETY_FACTOR,
)
from backend.engine.graph import RoadGraph, haversine_km
from backend.engine.models import (
    CampSeverity,
    Depot,
    DispatchApprovalStatus,
    DispatchOrder,
    ProcurementStatus,
    ReliefCamp,
    RoadStatus,
    RouteOption,
    Supplier,
    SupplyBundle,
    Vehicle,
    VehicleStatus,
    WorldSnapshot,
)
from backend.engine.simulator import SimulationEngine

_SEVERITY_RANK = {
    CampSeverity.CRITICAL: 0,
    CampSeverity.HIGH: 1,
    CampSeverity.MODERATE: 2,
}


@dataclass
class _CampAllocContext:
    """Shared allocation lookup state across greedy severity-ordered camp matching."""

    virtual_stock: dict[str, dict[str, int]]
    depot_map: dict[str, Depot]
    graph: RoadGraph
    weather_severity: int
    payload_caps: dict[tuple[str, str], float]
    camp_depots_used: dict[str, set[str]]


def _to_route_summary(route: RouteOption) -> RoutePlanSummary:
    """Project an engine RouteOption onto the serializable RoutePlanSummary schema."""
    return RoutePlanSummary(
        node_ids=route.node_ids,
        edge_ids=route.edge_ids,
        coordinates=route.coordinates,
        distance_km=route.distance_km,
        eta_minutes=route.eta_minutes,
        route_risk_score=route.route_risk_score,
        uses_flooded_segments=route.uses_flooded_segments,
    )


def solve_sentinel_fallback(engine: SimulationEngine) -> SentinelOutput:
    """Inspect weather telemetry and road network hazards deterministically."""
    snap = engine.get_snapshot()
    blocked_ids = [e.id for e in snap.edges if e.status == RoadStatus.BLOCKED]
    flooded_ids = [e.id for e in snap.edges if e.status == RoadStatus.FLOODED]
    high_risk_ids = [
        e.id
        for e in snap.edges
        if e.flood_risk_level >= FLOOD_WATCH_RISK_THRESHOLD and e.status == RoadStatus.OPEN
    ]

    hazard_zones: list[HazardZone] = []
    if flooded_ids:
        hazard_zones.append(
            HazardZone(
                zone_name="Musi Riverfront & Nagole Lowland Basin",
                hazard_type="FLASH_FLOOD",
                severity=max(8, snap.weather.severity_score),
                affected_edge_ids=flooded_ids,
                summary=(
                    f"{len(flooded_ids)} low-lying river basin segments inundated; "
                    f"rainfall at {snap.weather.rainfall_mm_hr} mm/hr."
                ),
            )
        )
    if blocked_ids:
        hazard_zones.append(
            HazardZone(
                zone_name="Chaderghat & Amberpet Arterial Bridge Corridor",
                hazard_type="BRIDGE_COLLAPSE",
                severity=10,
                affected_edge_ids=blocked_ids,
                summary=(
                    f"{len(blocked_ids)} primary arterial highway bridge segments structurally BLOCKED."
                ),
            )
        )
    if not hazard_zones and high_risk_ids:
        hazard_zones.append(
            HazardZone(
                zone_name="Musi River Basin Watch Zone",
                hazard_type="STORM_SURGE",
                severity=snap.weather.severity_score,
                affected_edge_ids=high_risk_ids,
                summary="Elevated monsoon runoff risk along Musi low-lying crossings; all corridors currently open.",
            )
        )

    advisory = (
        f"Weather severity {snap.weather.severity_score}/10 ({snap.weather.rainfall_mm_hr} mm/hr). "
        f"{len(blocked_ids)} BLOCKED and {len(flooded_ids)} FLOODED road segments detected. "
        f"{snap.weather.advisory}"
    )

    return SentinelOutput(
        hazard_zones=hazard_zones,
        weather_severity_score=snap.weather.severity_score,
        blocked_edge_ids=blocked_ids,
        flooded_edge_ids=flooded_ids,
        advisory_summary=advisory,
    )


_BUNDLE_ITEMS = (
    "water_liters",
    "trauma_kits",
    "food_rations",
    "portable_generators",
)
_STEP_REDUCTIONS = (
    ("water_liters", 25),
    ("food_rations", 10),
    ("portable_generators", 1),
    ("trauma_kits", 1),
)


def _extract_payload_caps(
    revision_requests: list[RevisionRequest] | None,
) -> dict[tuple[str, str], float]:
    """Extract strictest Coordinator payload caps per (depot_id, camp_id) pair."""
    caps: dict[tuple[str, str], float] = {}
    for req in revision_requests or []:
        if req.target_agent == "Inventory" and req.max_payload_kg is not None:
            key = (req.depot_id, req.camp_id)
            prev = caps.get(key)
            caps[key] = min(prev, req.max_payload_kg) if prev is not None else req.max_payload_kg
    return caps


def _collect_pending_camp_reserved(dispatches: list[DispatchOrder]) -> dict[str, dict[str, int]]:
    """Aggregate cargo reserved for pending human review so new dispatches avoid double-counting."""
    pending: dict[str, dict[str, int]] = {}
    for d in dispatches:
        if d.approval_status == DispatchApprovalStatus.REQUIRES_HUMAN_APPROVAL and not d.stock_committed:
            bucket = pending.setdefault(d.camp_id, dict.fromkeys(_BUNDLE_ITEMS, 0))
            for item, qty in d.cargo.as_dict().items():
                bucket[item] += qty
    return pending


def _scale_take_to_payload_cap(
    take: dict[str, int],
    stock: dict[str, int],
    rem: dict[str, int],
    pair_cap_kg: float,
) -> dict[str, int]:
    """Scale proposed allocation cargo down linearly until total weight fits within payload limits."""
    bundle_weight = SupplyBundle(**take).total_weight_kg()
    if bundle_weight <= pair_cap_kg:
        return take
    scale = (pair_cap_kg * PAYLOAD_SCALE_SAFETY_FACTOR) / bundle_weight
    scaled = {k: min(stock[k], rem[k], max(0, int(take[k] * scale))) for k in _BUNDLE_ITEMS}
    for key, step in _STEP_REDUCTIONS:
        while SupplyBundle(**scaled).total_weight_kg() > pair_cap_kg and scaled[key] >= step:
            scaled[key] -= step
    return scaled


def _allocate_camp_from_depots(
    camp: ReliefCamp,
    rem: dict[str, int],
    ctx: _CampAllocContext,
) -> list[AllocationItem]:
    """Allocate depot inventory nearest-safe-route first, spilling across depots if needed."""

    def rank_depot(depot_id: str) -> tuple[int, float]:
        depot = ctx.depot_map[depot_id]
        route = ctx.graph.find_safe_route(
            depot.node_id, camp.node_id, weather_severity=ctx.weather_severity
        )
        if route is not None:
            return (0, route.eta_minutes)
        return (1, haversine_km(depot.lat, depot.lng, camp.lat, camp.lng))

    ranked_depots = sorted(ctx.virtual_stock.keys(), key=rank_depot)
    camp_allocs: list[AllocationItem] = []
    made_progress = True

    while sum(rem.values()) > 0 and made_progress:
        made_progress = False
        for depot_id in ranked_depots:
            if sum(rem.values()) == 0:
                break
            stock = ctx.virtual_stock[depot_id]
            take = {item: min(rem[item], stock[item]) for item in _BUNDLE_ITEMS}
            if sum(take.values()) == 0:
                continue
            pair_cap_kg = (
                ctx.payload_caps.get((depot_id, camp.id), DEFAULT_TRUCK_PAYLOAD_CAP_KG)
                * PAYLOAD_SAFETY_MARGIN
            )
            take = _scale_take_to_payload_cap(take, stock, rem, pair_cap_kg)
            if sum(take.values()) == 0:
                continue

            made_progress = True
            for k, qty in take.items():
                stock[k] -= qty
                rem[k] -= qty
            ctx.camp_depots_used.setdefault(camp.id, set()).add(depot_id)
            camp_allocs.append(
                AllocationItem(
                    camp_id=camp.id,
                    camp_name=camp.name,
                    depot_id=depot_id,
                    depot_name=ctx.depot_map[depot_id].name,
                    water_liters=take["water_liters"],
                    trauma_kits=take["trauma_kits"],
                    food_rations=take["food_rations"],
                    portable_generators=take["portable_generators"],
                    estimated_weight_kg=SupplyBundle(**take).total_weight_kg(),
                    priority_reason=f"{camp.severity.value} camp demand matched to {ctx.depot_map[depot_id].name}.",
                )
            )
    return camp_allocs


def _compute_remaining_deficit(snap: WorldSnapshot, shortfalls: list[ShortfallItem]) -> dict[str, int]:
    """Subtract active PLACED/IN_TRANSIT procurement orders from total regional shortfalls."""
    deficit = dict.fromkeys(_BUNDLE_ITEMS, 0)
    for sf in shortfalls:
        deficit[sf.item_type] += sf.shortfall_qty
    for existing in snap.procurement_orders:
        if existing.status in (ProcurementStatus.PLACED, ProcurementStatus.IN_TRANSIT):
            for k, q in existing.items.as_dict().items():
                deficit[k] = max(0, deficit[k] - q)
    return deficit


def _plan_shortfall_procurement(
    snap: WorldSnapshot,
    graph: RoadGraph,
    shortfalls: list[ShortfallItem],
) -> list[ProcurementPlanItem]:
    """Select regional suppliers by safe transit time and reliability to close depot shortfalls."""
    if not shortfalls or not snap.suppliers:
        return []

    total_deficit = _compute_remaining_deficit(snap, shortfalls)
    if sum(total_deficit.values()) == 0:
        return []

    dest_depot = next((d for d in snap.depots if d.inventory.trauma_kits == 0), snap.depots[0])
    supplier_stock = {s.id: s.catalogue.as_dict() for s in snap.suppliers}
    severity = snap.weather.severity_score

    def rank_supplier(sup: Supplier) -> float:
        route = graph.find_safe_route(sup.node_id, dest_depot.node_id, weather_severity=severity)
        travel_min = route.eta_minutes if route is not None else 999.0
        return travel_min + (1.0 - sup.reliability) * 60.0

    orders: list[ProcurementPlanItem] = []
    for sup in sorted(snap.suppliers, key=rank_supplier):
        if sum(total_deficit.values()) == 0:
            break
        route = graph.find_safe_route(sup.node_id, dest_depot.node_id, weather_severity=severity)
        cat = supplier_stock[sup.id]
        order_items = {k: min(total_deficit[k], cat[k]) for k in _BUNDLE_ITEMS}
        if route is None or sum(order_items.values()) == 0:
            continue
        for k, qty in order_items.items():
            cat[k] -= qty
            total_deficit[k] -= qty
        lead_times = [sup.unit_lead_time_min.get(k, 10.0) for k, q in order_items.items() if q > 0]
        eta_min = round(route.eta_minutes + (max(lead_times) if lead_times else 10.0), 1)
        orders.append(
            ProcurementPlanItem(
                supplier_id=sup.id,
                supplier_name=sup.name,
                destination_id=dest_depot.id,
                destination_name=dest_depot.name,
                destination_type="DEPOT",
                water_liters=order_items["water_liters"],
                trauma_kits=order_items["trauma_kits"],
                food_rations=order_items["food_rations"],
                portable_generators=order_items["portable_generators"],
                eta_minutes=eta_min,
                rationale=(
                    f"Procuring shortfall replenishment from {sup.name} "
                    f"(reliability {int(sup.reliability * 100)}%, safe transit {route.eta_minutes} min) "
                    f"to {dest_depot.name}."
                ),
            )
        )
    return orders


def solve_inventory_fallback(
    engine: SimulationEngine,
    revision_requests: list[RevisionRequest] | None = None,
) -> InventoryOutput:
    """Match camp demands against depot inventory without exceeding stock or payload revisions."""
    snap = engine.get_snapshot()
    graph = engine.get_graph()
    pending_by_camp = _collect_pending_camp_reserved(snap.dispatches)
    alloc_ctx = _CampAllocContext(
        virtual_stock={d.id: d.inventory.as_dict() for d in snap.depots},
        depot_map={d.id: d for d in snap.depots},
        graph=graph,
        weather_severity=snap.weather.severity_score,
        payload_caps=_extract_payload_caps(revision_requests),
        camp_depots_used={},
    )

    sorted_camps = sorted(
        snap.camps,
        key=lambda c: (_SEVERITY_RANK[c.severity], -c.remaining_demands().total_units()),
    )

    allocations: list[AllocationItem] = []
    shortfalls: list[ShortfallItem] = []

    for camp in sorted_camps:
        raw_rem = camp.remaining_demands().as_dict()
        pending = pending_by_camp.get(camp.id, {})
        rem = {item: max(0, raw_rem[item] - pending.get(item, 0)) for item in raw_rem}
        if sum(rem.values()) == 0:
            continue

        original_rem = dict(rem)
        allocations.extend(_allocate_camp_from_depots(camp, rem, alloc_ctx))
        shortfalls.extend(
            ShortfallItem(
                camp_id=camp.id,
                item_type=item,
                requested_qty=original_rem[item],
                allocated_qty=original_rem[item] - rem[item],
                shortfall_qty=rem[item],
            )
            for item in _BUNDLE_ITEMS
            if rem[item] > 0
        )

    procurement_orders = _plan_shortfall_procurement(snap, graph, shortfalls)
    split_camps = [cid for cid, d_set in alloc_ctx.camp_depots_used.items() if len(d_set) > 1]
    split_required = len(split_camps) > 0
    rationale = (
        f"Evaluated {len(snap.camps)} relief camps in strict severity order (CRITICAL -> HIGH -> MODERATE). "
        f"Generated {len(allocations)} stock-capped depot allocations across {len(snap.depots)} depots"
        + (f" with multi-depot split fulfillment required for {', '.join(split_camps)}" if split_required else "")
        + (
            f"; placed {len(procurement_orders)} supplier procurement order(s) for {len(shortfalls)} shortfall item(s)."
            if procurement_orders
            else "."
        )
    )
    return InventoryOutput(
        allocations=allocations,
        shortfalls=shortfalls,
        procurement_orders=procurement_orders,
        split_fulfillment_required=split_required,
        split_camps=split_camps,
        rationale=rationale,
    )


def _score_fleet_vehicle(
    vehicle: Vehicle,
    rejected_vehicles: set[str],
    needed_depots: set[str],
    priority_camps: list[str],
    alloc_by_depot: dict[str, str],
) -> tuple[VehicleReadiness, bool, bool]:
    """Compute heuristic readiness score, actionable flag, and rerouting flag for one vehicle."""
    if vehicle.id in rejected_vehicles:
        return (
            VehicleReadiness(
                vehicle_id=vehicle.id,
                assigned_depot=vehicle.assigned_depot,
                status=vehicle.status.value,
                max_payload_kg=vehicle.max_payload_kg,
                fuel_range_km=vehicle.fuel_range_km,
                readiness_score=5.0,
                recommended_for_camp_id=vehicle.assigned_camp_id,
                notes=f"Excluded during negotiation revision ({vehicle.id} flagged infeasible).",
            ),
            False,
            False,
        )

    rec_camp = vehicle.assigned_camp_id
    is_available = vehicle.status != VehicleStatus.EN_ROUTE
    is_rerouting = vehicle.status == VehicleStatus.REROUTING

    if is_rerouting:
        score = 97.0
        note = f"Mid-journey diversion required from {vehicle.current_node_id} to {vehicle.assigned_camp_id}."
    elif vehicle.status == VehicleStatus.IDLE:
        score = 84.0 + min(10.0, vehicle.max_payload_kg / 700.0)
        if vehicle.assigned_depot in needed_depots:
            score += 4.0
        rec_camp = alloc_by_depot.get(
            vehicle.assigned_depot, priority_camps[0] if priority_camps else rec_camp
        )
        note = (
            f"Ready at {vehicle.assigned_depot} with {vehicle.max_payload_kg:.0f} kg payload "
            f"& {vehicle.fuel_range_km:.0f} km range."
        )
    elif vehicle.status == VehicleStatus.DELIVERED:
        score = 72.0
        note = f"Completed prior delivery at {vehicle.current_node_id}; ready for redeployment."
    else:
        score = 42.0
        note = f"Currently EN_ROUTE to {vehicle.assigned_camp_id} (ETA {vehicle.eta_minutes} min)."

    return (
        VehicleReadiness(
            vehicle_id=vehicle.id,
            assigned_depot=vehicle.assigned_depot,
            status=vehicle.status.value,
            max_payload_kg=vehicle.max_payload_kg,
            fuel_range_km=vehicle.fuel_range_km,
            readiness_score=round(min(100.0, score), 1),
            recommended_for_camp_id=rec_camp,
            notes=note,
        ),
        is_available,
        is_rerouting,
    )


def solve_fleet_fallback(
    engine: SimulationEngine,
    inventory_output: InventoryOutput | None = None,
    revision_requests: list[RevisionRequest] | None = None,
) -> FleetOutput:
    """Rank all 6 vehicles by operational availability, payload capacity, and depot proximity."""
    snap = engine.get_snapshot()
    rejected = {r.vehicle_id for r in (revision_requests or []) if r.target_agent == "Fleet"}
    if inventory_output is not None:
        needed_depots = {a.depot_id for a in inventory_output.allocations}
        priority_camps = [a.camp_id for a in inventory_output.allocations]
        alloc_by_depot = {a.depot_id: a.camp_id for a in inventory_output.allocations}
    else:
        needed_depots = {d.id for d in snap.depots if d.inventory.total_units() > 0}
        priority_camps = [
            c.id
            for c in sorted(snap.camps, key=lambda c: _SEVERITY_RANK[c.severity])
            if c.remaining_demands().total_units() > 0
        ]
        alloc_by_depot = {}

    ranked: list[VehicleReadiness] = []
    available_count = 0
    rerouting_count = 0
    for vehicle in snap.vehicles:
        vr, avail, reroute = _score_fleet_vehicle(
            vehicle, rejected, needed_depots, priority_camps, alloc_by_depot
        )
        ranked.append(vr)
        available_count += int(avail)
        rerouting_count += int(reroute)

    ranked.sort(key=lambda item: item.readiness_score, reverse=True)
    return FleetOutput(
        ranked_vehicles=ranked,
        available_count=available_count,
        rerouting_count=rerouting_count,
        rationale=(
            f"{rerouting_count} convoy(s) flagged REROUTING and {available_count} total vehicle(s) "
            f"available/actionable across TRK-01..TRK-06 based on payload capacity and depot staging."
        ),
    )


def _route_rerouting_vehicles(
    fleet_output: FleetOutput,
    vehicle_map: dict[str, Vehicle],
    camp_map: dict[str, ReliefCamp],
    graph: RoadGraph,
    weather_severity: int,
) -> tuple[list[DispatchRoutePlan], set[str], list[str]]:
    """Recompute safe A* diversion corridors for mid-journey REROUTING vehicles."""
    plans: list[DispatchRoutePlan] = []
    used: set[str] = set()
    avoided: list[str] = []
    for vr in fleet_output.ranked_vehicles:
        vehicle = vehicle_map.get(vr.vehicle_id)
        if vehicle is None or vehicle.status != VehicleStatus.REROUTING:
            continue
        camp = camp_map.get(vehicle.assigned_camp_id or "CAMP-MUSI")
        if camp is None:
            continue
        primary, backup = graph.find_primary_and_backup_routes(
            start_node=vehicle.current_node_id,
            end_node=camp.node_id,
            weather_severity=weather_severity,
        )
        if primary is None:
            continue
        used.add(vehicle.id)
        avoided.extend(primary.avoided_hazards)
        plans.append(
            DispatchRoutePlan(
                vehicle_id=vehicle.id,
                depot_id=vehicle.assigned_depot,
                camp_id=camp.id,
                primary_route=_to_route_summary(primary),
                backup_route=_to_route_summary(backup) if backup else None,
                avoided_hazards=primary.avoided_hazards,
            )
        )
    return plans, used, avoided


@dataclass
class _AllocationRoutingCtx:
    """Bundled lookups for assigning newly matched inventory allocations to ready vehicles."""

    ready_vehicles: list[Vehicle]
    camp_map: dict[str, ReliefCamp]
    depot_map: dict[str, Depot]
    graph: RoadGraph
    weather_severity: int


def _route_allocation_vehicles(
    inventory_output: InventoryOutput,
    ctx: _AllocationRoutingCtx,
) -> tuple[list[DispatchRoutePlan], list[str]]:
    """Assign each depot->camp allocation to a ready truck and plan its safe primary/backup paths."""
    plans: list[DispatchRoutePlan] = []
    avoided: list[str] = []
    for alloc in inventory_output.allocations:
        if not ctx.ready_vehicles:
            break
        camp = ctx.camp_map.get(alloc.camp_id)
        depot = ctx.depot_map.get(alloc.depot_id)
        if camp is None or depot is None:
            continue
        chosen_idx = next(
            (i for i, veh in enumerate(ctx.ready_vehicles) if veh.assigned_depot == alloc.depot_id),
            0,
        )
        vehicle = ctx.ready_vehicles.pop(chosen_idx)
        primary, backup = ctx.graph.find_primary_and_backup_routes(
            start_node=depot.node_id,
            end_node=camp.node_id,
            weather_severity=ctx.weather_severity,
        )
        if primary is None or primary.distance_km > vehicle.fuel_range_km:
            continue
        avoided.extend(primary.avoided_hazards)
        plans.append(
            DispatchRoutePlan(
                vehicle_id=vehicle.id,
                depot_id=depot.id,
                camp_id=camp.id,
                primary_route=_to_route_summary(primary),
                backup_route=_to_route_summary(backup) if backup else None,
                avoided_hazards=primary.avoided_hazards,
            )
        )
    return plans, avoided


def solve_routing_fallback(
    engine: SimulationEngine,
    sentinel_output: SentinelOutput,
    inventory_output: InventoryOutput,
    fleet_output: FleetOutput,
    revision_requests: list[RevisionRequest] | None = None,
) -> RoutingOutput:
    """Compute safe primary and backup routes for rerouting and newly matched vehicles."""
    snap = engine.get_snapshot()
    graph = engine.get_graph()
    camp_map = {c.id: c for c in snap.camps}
    vehicle_map = {v.id: v for v in snap.vehicles}
    depot_map = {d.id: d for d in snap.depots}
    excluded = {r.vehicle_id for r in (revision_requests or []) if r.target_agent == "Fleet"}

    route_plans, used_vehicles, all_avoided = _route_rerouting_vehicles(
        fleet_output, vehicle_map, camp_map, graph, sentinel_output.weather_severity_score
    )
    ready_vehicles = [
        vehicle_map[vr.vehicle_id]
        for vr in fleet_output.ranked_vehicles
        if vr.vehicle_id not in used_vehicles
        and vr.vehicle_id not in excluded
        and vehicle_map[vr.vehicle_id].status in (VehicleStatus.IDLE, VehicleStatus.DELIVERED)
    ]
    new_plans, new_avoided = _route_allocation_vehicles(
        inventory_output,
        _AllocationRoutingCtx(
            ready_vehicles=ready_vehicles,
            camp_map=camp_map,
            depot_map=depot_map,
            graph=graph,
            weather_severity=sentinel_output.weather_severity_score,
        ),
    )
    route_plans.extend(new_plans)
    all_avoided.extend(new_avoided)

    if route_plans:
        top_primary = route_plans[0].primary_route
        top_backup = route_plans[0].backup_route
    else:
        fallback_p, fallback_b = graph.find_primary_and_backup_routes(
            "DEP-SEC",
            "CAMP-MUSI",
            weather_severity=sentinel_output.weather_severity_score,
        )
        top_primary = (
            _to_route_summary(fallback_p)
            if fallback_p
            else RoutePlanSummary(node_ids=["DEP-SEC", "CAMP-MUSI"], edge_ids=[])
        )
        top_backup = _to_route_summary(fallback_b) if fallback_b else None

    return RoutingOutput(
        primary_route=top_primary,
        backup_route=top_backup,
        avoided_hazards=list(dict.fromkeys(all_avoided)),
        route_plans=route_plans,
        rationale=(
            f"Computed {len(route_plans)} hazard-aware A* route plan(s) strictly excluding "
            f"{len(sentinel_output.blocked_edge_ids)} BLOCKED segment(s) and penalizing "
            f"{len(sentinel_output.flooded_edge_ids)} FLOODED segment(s)."
        ),
    )


def _build_decision_for_plan(
    plan: DispatchRoutePlan,
    alloc_lookup: dict[tuple[str, str], AllocationItem],
    vehicle_map: dict[str, Vehicle],
    depot_map: dict[str, Depot],
    camp_map: dict[str, ReliefCamp],
) -> CoordinatorDispatchDecision | None:
    """Assemble one Coordinator dispatch decision with HITL threshold and rejected alternatives."""
    vehicle = vehicle_map.get(plan.vehicle_id)
    depot = depot_map.get(plan.depot_id)
    camp = camp_map.get(plan.camp_id)
    if vehicle is None or depot is None or camp is None:
        return None

    if vehicle.status == VehicleStatus.REROUTING and vehicle.cargo.total_units() > 0:
        cargo = vehicle.cargo.model_copy()
        rationale = (
            f"Mid-journey diversion for {vehicle.id} toward {camp.name} via "
            f"{' -> '.join(plan.primary_route.node_ids)} (ETA {plan.primary_route.eta_minutes} min, "
            f"risk {plan.primary_route.route_risk_score}/10), avoiding blocked/flooded corridors."
        )
    else:
        alloc = alloc_lookup.get((plan.depot_id, plan.camp_id))
        if alloc is None:
            return None
        cargo = SupplyBundle(
            water_liters=alloc.water_liters,
            trauma_kits=alloc.trauma_kits,
            food_rations=alloc.food_rations,
            portable_generators=alloc.portable_generators,
        )
        rationale = (
            f"Dispatched {vehicle.id} from {depot.name} to {camp.severity.value} camp {camp.name} "
            f"via {' -> '.join(plan.primary_route.node_ids)} ({plan.primary_route.distance_km} km, "
            f"ETA {plan.primary_route.eta_minutes} min). Chosen corridor minimizes flood exposure "
            f"(risk {plan.primary_route.route_risk_score}/10) over higher-risk direct riverfront paths."
        )

    risk_score = plan.primary_route.route_risk_score
    needs_human = risk_score > HUMAN_APPROVAL_RISK_THRESHOLD
    rejected = [
        f"Direct riverfront/arterial shortcut ({h})"
        for h in plan.avoided_hazards[:2]
    ]
    if plan.backup_route:
        delta_eta = max(0.0, round(plan.backup_route.eta_minutes - plan.primary_route.eta_minutes, 1))
        rejected.append(f"Backup corridor via {' -> '.join(plan.backup_route.node_ids)} (+{delta_eta} min)")

    return CoordinatorDispatchDecision(
        vehicle_id=vehicle.id,
        depot_id=depot.id,
        camp_id=camp.id,
        water_liters=cargo.water_liters,
        trauma_kits=cargo.trauma_kits,
        food_rations=cargo.food_rations,
        portable_generators=cargo.portable_generators,
        route_risk_score=risk_score,
        requires_human_approval=needs_human,
        approval_status="REQUIRES_HUMAN_APPROVAL" if needs_human else "APPROVED",
        alternatives_rejected=rejected or ["Longer Outer Ring Road peripheral detours"],
        rationale=rationale,
    )


def solve_coordinator_fallback(
    engine: SimulationEngine,
    sentinel_output: SentinelOutput,
    inventory_output: InventoryOutput,
    fleet_output: FleetOutput,
    routing_output: RoutingOutput,
    latency_ms: int,
) -> CoordinatorOutput:
    """Synthesize specialist outputs into conflict-free dispatch decisions."""
    snap = engine.get_snapshot()
    vehicle_map = {v.id: v for v in snap.vehicles}
    depot_map = {d.id: d for d in snap.depots}
    camp_map = {c.id: c for c in snap.camps}
    alloc_lookup = {(a.depot_id, a.camp_id): a for a in inventory_output.allocations}

    conflicts_resolved: list[str] = []
    if inventory_output.split_fulfillment_required:
        conflicts_resolved.append(
            f"Multi-depot split fulfillment activated for {', '.join(inventory_output.split_camps)} due to depot stock constraints."
        )
    if sentinel_output.blocked_edge_ids:
        conflicts_resolved.append(
            f"Bypassed blocked arterial segment(s): {', '.join(sentinel_output.blocked_edge_ids)}."
        )
    if sentinel_output.flooded_edge_ids:
        conflicts_resolved.append(
            f"Diverted around flooded basin segment(s): {', '.join(sentinel_output.flooded_edge_ids)}."
        )

    decisions: list[CoordinatorDispatchDecision] = []
    for plan in routing_output.route_plans:
        dec = _build_decision_for_plan(plan, alloc_lookup, vehicle_map, depot_map, camp_map)
        if dec is not None:
            decisions.append(dec)

    review_count = sum(1 for d in decisions if d.requires_human_approval)
    summary_rationale = (
        f"Synthesized telemetry from Sentinel (weather {sentinel_output.weather_severity_score}/10), "
        f"Inventory ({len(inventory_output.allocations)} stock-verified allocations), Fleet ({fleet_output.available_count} ready units), "
        f"and Router ({len(routing_output.route_plans)} safe A* corridors). "
        f"Issued {len(decisions)} dispatch order(s); {review_count} flagged REQUIRES_HUMAN_APPROVAL (risk > 7.0)."
    )

    return CoordinatorOutput(
        dispatches=decisions,
        decision_rationale=summary_rationale,
        conflicts_resolved=conflicts_resolved,
        swarm_latency_ms=max(1, latency_ms),
        requires_human_review_count=review_count,
    )
