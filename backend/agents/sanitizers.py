"""Sanitization guards clamping LLM agent proposals against real engine constraints."""

from __future__ import annotations

from backend.agents.fallback_solvers import solve_inventory_fallback, solve_routing_fallback
from backend.agents.schemas import (
    AllocationItem,
    FleetOutput,
    InventoryOutput,
    ProcurementPlanItem,
    RoutingOutput,
    SentinelOutput,
)
from backend.engine.models import RoadStatus, SupplyBundle, VehicleStatus, WorldSnapshot
from backend.engine.simulator import SimulationEngine


def _sanitize_procurement_plans(
    snap: WorldSnapshot,
    proposals: list[ProcurementPlanItem],
) -> list[ProcurementPlanItem]:
    """Clamp LLM-proposed procurement orders against live supplier catalogue quantities."""
    sup_stock = {s.id: s.catalogue.as_dict() for s in snap.suppliers}
    sup_names = {s.id: s.name for s in snap.suppliers}
    valid_dests: dict[str, tuple[str, str]] = {d.id: (d.name, "DEPOT") for d in snap.depots}
    valid_dests.update({c.id: (c.name, "CAMP") for c in snap.camps})

    clean_procurements: list[ProcurementPlanItem] = []
    for plan in proposals:
        if plan.supplier_id not in sup_stock or plan.destination_id not in valid_dests:
            continue
        cat = sup_stock[plan.supplier_id]
        water = min(max(0, plan.water_liters), cat["water_liters"])
        trauma = min(max(0, plan.trauma_kits), cat["trauma_kits"])
        food = min(max(0, plan.food_rations), cat["food_rations"])
        gens = min(max(0, plan.portable_generators), cat["portable_generators"])
        if water + trauma + food + gens == 0:
            continue
        cat["water_liters"] -= water
        cat["trauma_kits"] -= trauma
        cat["food_rations"] -= food
        cat["portable_generators"] -= gens
        dest_name, dest_type = valid_dests[plan.destination_id]
        clean_procurements.append(
            ProcurementPlanItem(
                supplier_id=plan.supplier_id,
                supplier_name=sup_names[plan.supplier_id],
                destination_id=plan.destination_id,
                destination_name=dest_name,
                destination_type=dest_type,  # type: ignore[arg-type]
                water_liters=water,
                trauma_kits=trauma,
                food_rations=food,
                portable_generators=gens,
                eta_minutes=max(1.0, plan.eta_minutes),
                rationale=plan.rationale,
            )
        )
    return clean_procurements


def sanitize_inventory_output(engine: SimulationEngine, inv: InventoryOutput) -> InventoryOutput:
    """Clamp LLM allocations and procurement orders so cumulative stock stays non-negative."""
    snap = engine.get_snapshot()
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
        return solve_inventory_fallback(engine)

    clean_procurements = _sanitize_procurement_plans(snap, inv.procurement_orders)
    split_camps = [cid for cid, depots in camp_depots.items() if len(depots) > 1]
    return InventoryOutput(
        allocations=clean_allocations,
        shortfalls=inv.shortfalls,
        procurement_orders=clean_procurements,
        split_fulfillment_required=len(split_camps) > 0,
        split_camps=split_camps,
        rationale=inv.rationale,
    )


def sanitize_routing_output(
    engine: SimulationEngine,
    routing: RoutingOutput,
    sentinel: SentinelOutput,
    inventory: InventoryOutput,
    fleet: FleetOutput,
) -> RoutingOutput:
    """Verify planned corridors against the live road graph and guarantee zero BLOCKED edges."""
    snap = engine.get_snapshot()
    graph = engine.get_graph()
    blocked_ids = {e.id for e in snap.edges if e.status == RoadStatus.BLOCKED}
    camp_map = {c.id: c for c in snap.camps}
    depot_map = {d.id: d for d in snap.depots}
    vehicle_map = {v.id: v for v in snap.vehicles}

    if not routing.route_plans:
        return solve_routing_fallback(engine, sentinel, inventory, fleet)

    valid_plans = []
    for plan in routing.route_plans:
        veh = vehicle_map.get(plan.vehicle_id)
        camp = camp_map.get(plan.camp_id)
        depot = depot_map.get(plan.depot_id)
        if veh is None or camp is None or depot is None:
            continue

        start_node = (
            veh.current_node_id if veh.status == VehicleStatus.REROUTING else depot.node_id
        )
        primary, backup = graph.find_primary_and_backup_routes(
            start_node=start_node,
            end_node=camp.node_id,
            weather_severity=sentinel.weather_severity_score,
        )
        if primary is None or (set(primary.edge_ids) & blocked_ids):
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
        return solve_routing_fallback(engine, sentinel, inventory, fleet)

    routing.route_plans = valid_plans
    routing.primary_route = valid_plans[0].primary_route
    routing.backup_route = valid_plans[0].backup_route
    return routing
