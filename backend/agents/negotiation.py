"""Constraint validation and bounded negotiation helpers for the Swarm Coordinator."""

from __future__ import annotations

from dataclasses import dataclass, field

from backend.agents.schemas import (
    CoordinatorDispatchDecision,
    CoordinatorOutput,
    DispatchRoutePlan,
    RevisionRequest,
    RoutingOutput,
)
from backend.engine.models import Depot, RoadStatus, SupplyBundle, Vehicle, VehicleStatus
from backend.engine.simulator import SimulationEngine


@dataclass
class DraftValidationContext:
    """Shared lookup state accumulated while validating tentative Coordinator dispatches."""

    depot_map: dict[str, Depot]
    vehicle_map: dict[str, Vehicle]
    blocked_ids: set[str]
    plan_by_vehicle: dict[str, DispatchRoutePlan]
    round_number: int
    cumulative_draw: dict[str, dict[str, int]] = field(default_factory=dict)


def _check_cargo_and_stock(
    dec: CoordinatorDispatchDecision,
    vehicle: Vehicle,
    ctx: DraftValidationContext,
) -> list[RevisionRequest]:
    """Validate truck payload limits and cumulative depot inventory withdrawals."""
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
                round_number=ctx.round_number,
                target_agent="Inventory",
                failure_type="PAYLOAD_OVERLOAD",
                vehicle_id=vehicle.id,
                depot_id=dec.depot_id,
                camp_id=dec.camp_id,
                max_payload_kg=vehicle.max_payload_kg,
                details=f"{vehicle.id} overloaded ({weight} kg > {vehicle.max_payload_kg} kg max payload)",
            )
        )

    depot = ctx.depot_map.get(dec.depot_id)
    if depot is not None:
        used = ctx.cumulative_draw.setdefault(
            depot.id,
            {"water_liters": 0, "trauma_kits": 0, "food_rations": 0, "portable_generators": 0},
        )
        avail = depot.inventory.as_dict()
        over_items = [k for k, q in cargo.as_dict().items() if used[k] + q > avail[k]]
        if over_items:
            reqs.append(
                RevisionRequest(
                    round_number=ctx.round_number,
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


def _check_route(
    dec: CoordinatorDispatchDecision,
    vehicle: Vehicle,
    ctx: DraftValidationContext,
) -> RevisionRequest | None:
    """Verify assigned vehicle has a passable route within fuel range."""
    plan = ctx.plan_by_vehicle.get(vehicle.id)
    if plan is None:
        return RevisionRequest(
            round_number=ctx.round_number,
            target_agent="Router",
            failure_type="NO_ROUTE",
            vehicle_id=vehicle.id,
            depot_id=dec.depot_id,
            camp_id=dec.camp_id,
            details=f"No route plan available for {vehicle.id} -> {dec.camp_id}",
        )
    if set(plan.primary_route.edge_ids) & ctx.blocked_ids:
        return RevisionRequest(
            round_number=ctx.round_number,
            target_agent="Router",
            failure_type="ROUTE_BLOCKED",
            vehicle_id=vehicle.id,
            depot_id=dec.depot_id,
            camp_id=dec.camp_id,
            details=f"Route for {vehicle.id} intersects BLOCKED edge(s)",
        )
    if plan.primary_route.distance_km > vehicle.fuel_range_km:
        return RevisionRequest(
            round_number=ctx.round_number,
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


def validate_coordinator_draft(
    engine: SimulationEngine,
    coord_out: CoordinatorOutput,
    route_out: RoutingOutput,
    round_number: int,
) -> list[RevisionRequest]:
    """Validate every drafted dispatch against stock, payload, range, and blocked roads."""
    snap = engine.get_snapshot()
    ctx = DraftValidationContext(
        depot_map={d.id: d for d in snap.depots},
        vehicle_map={v.id: v for v in snap.vehicles},
        blocked_ids={e.id for e in snap.edges if e.status == RoadStatus.BLOCKED},
        plan_by_vehicle={p.vehicle_id: p for p in route_out.route_plans},
        round_number=round_number,
    )
    requests: list[RevisionRequest] = []
    for dec in coord_out.dispatches:
        vehicle = ctx.vehicle_map.get(dec.vehicle_id)
        if vehicle is None:
            requests.append(
                RevisionRequest(
                    round_number=round_number,
                    target_agent="Fleet",
                    failure_type="VEHICLE_UNAVAILABLE",
                    vehicle_id=dec.vehicle_id,
                    depot_id=dec.depot_id,
                    camp_id=dec.camp_id,
                    details=f"Vehicle {dec.vehicle_id} not found or unavailable.",
                )
            )
            continue

        is_reroute = (
            vehicle.status == VehicleStatus.REROUTING
            and vehicle.assigned_camp_id == dec.camp_id
            and vehicle.cargo.total_units() > 0
        )
        if not is_reroute:
            requests.extend(_check_cargo_and_stock(dec, vehicle, ctx))
        if (route_req := _check_route(dec, vehicle, ctx)) is not None:
            requests.append(route_req)
    return requests


def format_revision_resolution(req: RevisionRequest) -> str:
    """Produce concise plain-English negotiation resolution text for traces."""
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
