"""Deterministic constraint-based fallback solvers for all 5 swarm agents."""

from __future__ import annotations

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
from backend.engine.graph import haversine_km
from backend.engine.models import (
    CampSeverity,
    DispatchApprovalStatus,
    ProcurementStatus,
    ReliefCamp,
    RoadStatus,
    RouteOption,
    Supplier,
    SupplyBundle,
    VehicleStatus,
)
from backend.engine.simulator import SimulationEngine

_SEVERITY_RANK = {
    CampSeverity.CRITICAL: 0,
    CampSeverity.HIGH: 1,
    CampSeverity.MODERATE: 2,
}


def _to_route_summary(route: RouteOption) -> RoutePlanSummary:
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
        e.id for e in snap.edges if e.flood_risk_level >= 7 and e.status == RoadStatus.OPEN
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


def solve_inventory_fallback(
    engine: SimulationEngine,
    revision_requests: list[RevisionRequest] | None = None,
) -> InventoryOutput:
    """Match camp demands against depot inventory without exceeding stock or payload revisions."""
    snap = engine.get_snapshot()
    graph = engine.get_graph()

    payload_caps: dict[tuple[str, str], float] = {}
    if revision_requests:
        for req in revision_requests:
            if req.target_agent == "Inventory" and req.max_payload_kg is not None:
                key = (req.depot_id, req.camp_id)
                prev = payload_caps.get(key)
                payload_caps[key] = (
                    min(prev, req.max_payload_kg) if prev is not None else req.max_payload_kg
                )

    # Track virtual stock so cumulative allocations never exceed depot stock
    virtual_stock: dict[str, dict[str, int]] = {
        d.id: d.inventory.as_dict() for d in snap.depots
    }
    depot_map = {d.id: d for d in snap.depots}

    # Account for cargo already reserved in pending-approval dispatches
    pending_by_camp: dict[str, dict[str, int]] = {}
    for d in snap.dispatches:
        if d.approval_status == DispatchApprovalStatus.REQUIRES_HUMAN_APPROVAL and not d.stock_committed:
            bucket = pending_by_camp.setdefault(
                d.camp_id,
                {"water_liters": 0, "trauma_kits": 0, "food_rations": 0, "portable_generators": 0},
            )
            for item, qty in d.cargo.as_dict().items():
                bucket[item] += qty

    sorted_camps = sorted(
        snap.camps,
        key=lambda c: (_SEVERITY_RANK[c.severity], -c.remaining_demands().total_units()),
    )

    allocations: list[AllocationItem] = []
    shortfalls: list[ShortfallItem] = []
    camp_depots_used: dict[str, set[str]] = {}

    for camp in sorted_camps:
        raw_rem = camp.remaining_demands().as_dict()
        pending = pending_by_camp.get(camp.id, {})
        rem = {
            item: max(0, raw_rem[item] - pending.get(item, 0))
            for item in raw_rem
        }
        if sum(rem.values()) == 0:
            continue

        # Sort depots by safe road ETA (fallback to great-circle distance)
        def depot_rank_key(
            depot_id: str, target_camp: ReliefCamp = camp
        ) -> tuple[int, float]:
            d = depot_map[depot_id]
            route = graph.find_safe_route(
                d.node_id,
                target_camp.node_id,
                weather_severity=snap.weather.severity_score,
            )
            if route is not None:
                return (0, route.eta_minutes)
            return (1, haversine_km(d.lat, d.lng, target_camp.lat, target_camp.lng))

        ranked_depots = sorted(virtual_stock.keys(), key=depot_rank_key)
        original_rem = dict(rem)

        # Allocate in practical truckload chunks across reachable depots until met or exhausted
        made_progress = True
        while sum(rem.values()) > 0 and made_progress:
            made_progress = False
            for depot_id in ranked_depots:
                if sum(rem.values()) == 0:
                    break
                stock = virtual_stock[depot_id]
                take = {
                    item: min(rem[item], stock[item])
                    for item in ("water_liters", "trauma_kits", "food_rations", "portable_generators")
                }
                if sum(take.values()) == 0:
                    continue

                bundle = SupplyBundle(**take)
                pair_cap_kg = payload_caps.get((depot_id, camp.id), 5800.0) * 0.96
                if bundle.total_weight_kg() > pair_cap_kg:
                    scale = (pair_cap_kg * 0.97) / bundle.total_weight_kg()
                    take = {
                        "water_liters": int(take["water_liters"] * scale),
                        "trauma_kits": min(
                            stock["trauma_kits"],
                            rem["trauma_kits"],
                            max(0, int(take["trauma_kits"] * scale)),
                        )
                        if take["trauma_kits"] > 0
                        else 0,
                        "food_rations": int(take["food_rations"] * scale),
                        "portable_generators": min(
                            stock["portable_generators"],
                            rem["portable_generators"],
                            max(0, int(take["portable_generators"] * scale)),
                        ),
                    }
                    for k in take:
                        take[k] = min(take[k], stock[k], rem[k])
                    while SupplyBundle(**take).total_weight_kg() > pair_cap_kg and take["water_liters"] > 25:
                        take["water_liters"] -= 25
                    while SupplyBundle(**take).total_weight_kg() > pair_cap_kg and take["food_rations"] > 10:
                        take["food_rations"] -= 10
                    while SupplyBundle(**take).total_weight_kg() > pair_cap_kg and take["portable_generators"] > 0:
                        take["portable_generators"] -= 1
                    while SupplyBundle(**take).total_weight_kg() > pair_cap_kg and take["trauma_kits"] > 0:
                        take["trauma_kits"] -= 1

                if sum(take.values()) == 0:
                    continue

                made_progress = True
                for k, qty in take.items():
                    stock[k] -= qty
                    rem[k] -= qty

                camp_depots_used.setdefault(camp.id, set()).add(depot_id)
                weight_kg = SupplyBundle(**take).total_weight_kg()
                allocations.append(
                    AllocationItem(
                        camp_id=camp.id,
                        camp_name=camp.name,
                        depot_id=depot_id,
                        depot_name=depot_map[depot_id].name,
                        water_liters=take["water_liters"],
                        trauma_kits=take["trauma_kits"],
                        food_rations=take["food_rations"],
                        portable_generators=take["portable_generators"],
                        estimated_weight_kg=weight_kg,
                        priority_reason=f"{camp.severity.value} camp demand matched to {depot_map[depot_id].name}.",
                    )
                )

        for item in ("water_liters", "trauma_kits", "food_rations", "portable_generators"):
            if rem[item] > 0:
                shortfalls.append(
                    ShortfallItem(
                        camp_id=camp.id,
                        item_type=item,
                        requested_qty=original_rem[item],
                        allocated_qty=original_rem[item] - rem[item],
                        shortfall_qty=rem[item],
                    )
                )

    # Plan supplier procurement orders for any remaining depot-wide shortfalls
    procurement_orders: list[ProcurementPlanItem] = []
    if shortfalls and snap.suppliers:
        in_flight_by_item: dict[str, int] = {
            "water_liters": 0,
            "trauma_kits": 0,
            "food_rations": 0,
            "portable_generators": 0,
        }
        for existing in snap.procurement_orders:
            if existing.status in (ProcurementStatus.PLACED, ProcurementStatus.IN_TRANSIT):
                for k, q in existing.items.as_dict().items():
                    in_flight_by_item[k] += q

        total_deficit = {
            "water_liters": 0,
            "trauma_kits": 0,
            "food_rations": 0,
            "portable_generators": 0,
        }
        for sf in shortfalls:
            total_deficit[sf.item_type] += sf.shortfall_qty
        for k in total_deficit:
            total_deficit[k] = max(0, total_deficit[k] - in_flight_by_item[k])

        if sum(total_deficit.values()) > 0:
            # Prefer replenishing the primary stocked-out depot (or nearest central depot DEP-SEC/DEP-HYD-N)
            dest_depot = next(
                (d for d in snap.depots if d.inventory.trauma_kits == 0),
                snap.depots[0],
            )
            supplier_stock = {
                s.id: s.catalogue.as_dict() for s in snap.suppliers
            }

            def supplier_rank_key(sup: Supplier) -> float:
                route = graph.find_safe_route(
                    sup.node_id,
                    dest_depot.node_id,
                    weather_severity=snap.weather.severity_score,
                )
                travel_min = route.eta_minutes if route is not None else 999.0
                # Lower score is better: balance safe travel time with reliability penalty
                return travel_min + (1.0 - sup.reliability) * 60.0

            for sup in sorted(snap.suppliers, key=supplier_rank_key):
                if sum(total_deficit.values()) == 0:
                    break
                route = graph.find_safe_route(
                    sup.node_id,
                    dest_depot.node_id,
                    weather_severity=snap.weather.severity_score,
                )
                if route is None:
                    continue
                cat = supplier_stock[sup.id]
                order_items = {
                    k: min(total_deficit[k], cat[k])
                    for k in ("water_liters", "trauma_kits", "food_rations", "portable_generators")
                }
                if sum(order_items.values()) == 0:
                    continue
                for k, qty in order_items.items():
                    cat[k] -= qty
                    total_deficit[k] -= qty

                lead_times = [
                    sup.unit_lead_time_min.get(k, 10.0)
                    for k, qty in order_items.items()
                    if qty > 0
                ]
                eta_min = round(route.eta_minutes + (max(lead_times) if lead_times else 10.0), 1)
                procurement_orders.append(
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

    split_camps = [cid for cid, d_set in camp_depots_used.items() if len(d_set) > 1]
    split_required = len(split_camps) > 0

    rationale = (
        f"Evaluated {len(snap.camps)} relief camps in strict severity order (CRITICAL -> HIGH -> MODERATE). "
        f"Generated {len(allocations)} stock-capped depot allocations across {len(snap.depots)} depots"
        + (
            f" with multi-depot split fulfillment required for {', '.join(split_camps)}"
            if split_required
            else ""
        )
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


def solve_fleet_fallback(
    engine: SimulationEngine,
    inventory_output: InventoryOutput | None = None,
    revision_requests: list[RevisionRequest] | None = None,
) -> FleetOutput:
    """Rank all 6 vehicles by operational availability, payload capacity, and depot proximity."""
    snap = engine.get_snapshot()
    rejected_vehicles = {
        r.vehicle_id
        for r in (revision_requests or [])
        if r.target_agent == "Fleet"
    }
    if inventory_output is not None:
        needed_depots = {a.depot_id for a in inventory_output.allocations}
        priority_camps = [a.camp_id for a in inventory_output.allocations]
    else:
        needed_depots = {d.id for d in snap.depots if d.inventory.total_units() > 0}
        priority_camps = [
            c.id
            for c in sorted(snap.camps, key=lambda c: _SEVERITY_RANK[c.severity])
            if c.remaining_demands().total_units() > 0
        ]

    ranked: list[VehicleReadiness] = []
    available_count = 0
    rerouting_count = 0

    for vehicle in snap.vehicles:
        score = 50.0
        rec_camp: str | None = vehicle.assigned_camp_id
        note = ""

        if vehicle.id in rejected_vehicles:
            score = 5.0
            note = f"Excluded during negotiation revision ({vehicle.id} flagged infeasible)."
        elif vehicle.status == VehicleStatus.REROUTING:
            rerouting_count += 1
            available_count += 1
            score = 97.0
            note = f"Mid-journey diversion required from {vehicle.current_node_id} to {vehicle.assigned_camp_id}."
        elif vehicle.status == VehicleStatus.IDLE:
            available_count += 1
            score = 84.0 + min(10.0, vehicle.max_payload_kg / 700.0)
            if vehicle.assigned_depot in needed_depots:
                score += 4.0
                if inventory_output is not None:
                    for alloc in inventory_output.allocations:
                        if alloc.depot_id == vehicle.assigned_depot:
                            rec_camp = alloc.camp_id
                            break
                elif priority_camps:
                    rec_camp = priority_camps[0]
            elif priority_camps:
                rec_camp = priority_camps[0]
            note = f"Ready at {vehicle.assigned_depot} with {vehicle.max_payload_kg:.0f} kg payload & {vehicle.fuel_range_km:.0f} km range."
        elif vehicle.status == VehicleStatus.DELIVERED:
            available_count += 1
            score = 72.0
            note = f"Completed prior delivery at {vehicle.current_node_id}; ready for redeployment."
        else:
            score = 42.0
            note = f"Currently EN_ROUTE to {vehicle.assigned_camp_id} (ETA {vehicle.eta_minutes} min)."

        ranked.append(
            VehicleReadiness(
                vehicle_id=vehicle.id,
                assigned_depot=vehicle.assigned_depot,
                status=vehicle.status.value,
                max_payload_kg=vehicle.max_payload_kg,
                fuel_range_km=vehicle.fuel_range_km,
                readiness_score=round(min(100.0, score), 1),
                recommended_for_camp_id=rec_camp,
                notes=note,
            )
        )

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
    excluded_vehicles = {
        r.vehicle_id
        for r in (revision_requests or [])
        if r.target_agent == "Fleet"
    }

    route_plans: list[DispatchRoutePlan] = []
    used_vehicles: set[str] = set()
    all_avoided: list[str] = []

    # 1. Immediately resolve any REROUTING mid-journey trucks
    for vr in fleet_output.ranked_vehicles:
        vehicle = vehicle_map.get(vr.vehicle_id)
        if vehicle is None or vehicle.status != VehicleStatus.REROUTING:
            continue
        target_camp_id = vehicle.assigned_camp_id or "CAMP-MUSI"
        camp = camp_map.get(target_camp_id)
        if camp is None:
            continue

        primary, backup = graph.find_primary_and_backup_routes(
            start_node=vehicle.current_node_id,
            end_node=camp.node_id,
            weather_severity=sentinel_output.weather_severity_score,
        )
        if primary is None:
            continue

        used_vehicles.add(vehicle.id)
        all_avoided.extend(primary.avoided_hazards)
        route_plans.append(
            DispatchRoutePlan(
                vehicle_id=vehicle.id,
                depot_id=vehicle.assigned_depot,
                camp_id=camp.id,
                primary_route=_to_route_summary(primary),
                backup_route=_to_route_summary(backup) if backup else None,
                avoided_hazards=primary.avoided_hazards,
            )
        )

    # 2. Pair available IDLE / DELIVERED vehicles with priority allocations
    ready_vehicles = [
        vehicle_map[vr.vehicle_id]
        for vr in fleet_output.ranked_vehicles
        if vr.vehicle_id not in used_vehicles
        and vr.vehicle_id not in excluded_vehicles
        and vehicle_map[vr.vehicle_id].status in (VehicleStatus.IDLE, VehicleStatus.DELIVERED)
    ]

    for alloc in inventory_output.allocations:
        if not ready_vehicles:
            break
        camp = camp_map.get(alloc.camp_id)
        depot = depot_map.get(alloc.depot_id)
        if camp is None or depot is None:
            continue

        # Prefer vehicle stationed at the same depot with sufficient payload
        chosen_idx = 0
        for idx, veh in enumerate(ready_vehicles):
            if veh.assigned_depot == alloc.depot_id:
                chosen_idx = idx
                break

        vehicle = ready_vehicles.pop(chosen_idx)
        start_node = depot.node_id
        primary, backup = graph.find_primary_and_backup_routes(
            start_node=start_node,
            end_node=camp.node_id,
            weather_severity=sentinel_output.weather_severity_score,
        )
        if primary is None or primary.distance_km > vehicle.fuel_range_km:
            continue

        used_vehicles.add(vehicle.id)
        all_avoided.extend(primary.avoided_hazards)
        route_plans.append(
            DispatchRoutePlan(
                vehicle_id=vehicle.id,
                depot_id=depot.id,
                camp_id=camp.id,
                primary_route=_to_route_summary(primary),
                backup_route=_to_route_summary(backup) if backup else None,
                avoided_hazards=primary.avoided_hazards,
            )
        )

    dedup_avoided = list(dict.fromkeys(all_avoided))
    if route_plans:
        top_plan = route_plans[0]
        top_primary = top_plan.primary_route
        top_backup = top_plan.backup_route
    else:
        # Baseline fallback route summary when all vehicles are already smoothly en-route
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
        avoided_hazards=dedup_avoided,
        route_plans=route_plans,
        rationale=(
            f"Computed {len(route_plans)} hazard-aware A* route plan(s) strictly excluding "
            f"{len(sentinel_output.blocked_edge_ids)} BLOCKED segment(s) and penalizing "
            f"{len(sentinel_output.flooded_edge_ids)} FLOODED segment(s)."
        ),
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

    # Index allocations by (depot_id, camp_id)
    alloc_lookup: dict[tuple[str, str], AllocationItem] = {}
    for alloc in inventory_output.allocations:
        alloc_lookup[(alloc.depot_id, alloc.camp_id)] = alloc

    decisions: list[CoordinatorDispatchDecision] = []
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

    for plan in routing_output.route_plans:
        vehicle = vehicle_map.get(plan.vehicle_id)
        depot = depot_map.get(plan.depot_id)
        camp = camp_map.get(plan.camp_id)
        if vehicle is None or depot is None or camp is None:
            continue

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
                continue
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
        needs_human = risk_score > 7.0
        rejected = [
            f"Direct riverfront/arterial shortcut ({h})"
            for h in plan.avoided_hazards[:2]
        ]
        if plan.backup_route:
            rejected.append(
                f"Backup corridor via {' -> '.join(plan.backup_route.node_ids)} "
                f"(+{max(0.0, round(plan.backup_route.eta_minutes - plan.primary_route.eta_minutes, 1))} min)"
            )

        decisions.append(
            CoordinatorDispatchDecision(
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
        )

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
