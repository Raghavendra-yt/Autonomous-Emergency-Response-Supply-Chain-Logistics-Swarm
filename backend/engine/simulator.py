"""Stateful deterministic disaster logistics simulation engine."""

from __future__ import annotations

import threading
from datetime import UTC, datetime

from backend.engine.constants import FULL_PROGRESS_PCT, HUMAN_APPROVAL_RISK_THRESHOLD
from backend.engine.graph import RoadGraph
from backend.engine.models import (
    CampSeverity,
    Depot,
    DispatchApprovalStatus,
    DispatchOrder,
    DisruptionType,
    KpiMetrics,
    ProcurementOrder,
    ProcurementStatus,
    ReliefCamp,
    RoadEdge,
    RoadNode,
    RoadStatus,
    RouteOption,
    Supplier,
    SupplyBundle,
    Vehicle,
    VehicleStatus,
    WeatherTelemetry,
    WorldSnapshot,
)
from backend.engine.seed_data import (
    build_seed_camps,
    build_seed_depots,
    build_seed_edges,
    build_seed_nodes,
    build_seed_suppliers,
    build_seed_vehicles,
    build_seed_weather,
)


def _interpolate_polyline(coords: list[list[float]], progress_pct: float) -> tuple[float, float]:
    """Interpolate [lat, lng] along a route polyline given progress in [0, 100]."""
    if not coords:
        return 17.3850, 78.4867
    if len(coords) == 1 or progress_pct <= 0:
        return coords[0][0], coords[0][1]
    if progress_pct >= FULL_PROGRESS_PCT:
        return coords[-1][0], coords[-1][1]

    ratio = progress_pct / FULL_PROGRESS_PCT
    total_segments = len(coords) - 1
    scaled = ratio * total_segments
    seg_idx = min(total_segments - 1, int(scaled))
    local_t = scaled - seg_idx
    lat = coords[seg_idx][0] + (coords[seg_idx + 1][0] - coords[seg_idx][0]) * local_t
    lng = coords[seg_idx][1] + (coords[seg_idx + 1][1] - coords[seg_idx][1]) * local_t
    return round(lat, 6), round(lng, 6)


class SimulationEngine:
    """Thread-safe world state manager and constraint enforcer."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.nodes: list[RoadNode] = []
        self.edges: list[RoadEdge] = []
        self.depots: list[Depot] = []
        self.suppliers: list[Supplier] = []
        self.camps: list[ReliefCamp] = []
        self.vehicles: list[Vehicle] = []
        self.dispatches: list[DispatchOrder] = []
        self.procurement_orders: list[ProcurementOrder] = []
        self.weather: WeatherTelemetry = build_seed_weather()
        self.active_disruption: str | None = None
        self.last_swarm_latency_ms: int = 0
        self.event_log: list[str] = []
        self.reset()

    def reset(self) -> WorldSnapshot:
        """Reset all depots, suppliers, fleet vehicles, camps, and roads to baseline state."""
        with self._lock:
            self.nodes = build_seed_nodes()
            self.edges = build_seed_edges(self.nodes)
            self.depots = build_seed_depots()
            self.suppliers = build_seed_suppliers()
            self.camps = build_seed_camps()
            self.vehicles, self.dispatches = build_seed_vehicles(self.nodes)
            self.procurement_orders = []
            self.weather = build_seed_weather()
            self.active_disruption = None
            self.last_swarm_latency_ms = 0
            self.event_log = [
                "System initialized with Hyderabad & Telangana regional logistics grid.",
                "TRK-01 en route from Secunderabad to Musi Riverfront Camp via Amberpet-Chaderghat Bridge.",
                "TRK-05 en route from Secunderabad to Nagole Basin Shelter via Tank Bund Arterial Highway.",
            ]
            return self.get_snapshot()

    def _now_iso(self) -> str:
        return datetime.now(UTC).isoformat()

    def _append_log(self, message: str) -> None:
        ts = datetime.now(UTC).strftime("%H:%M:%S UTC")
        self.event_log.insert(0, f"[{ts}] {message}")
        self.event_log = self.event_log[:30]

    def get_graph(self) -> RoadGraph:
        """Return live weighted road graph reflecting current edge statuses."""
        with self._lock:
            return RoadGraph(
                nodes=[n.model_copy() for n in self.nodes],
                edges=[e.model_copy() for e in self.edges],
            )

    def _get_depot_mut(self, depot_id: str) -> Depot | None:
        for d in self.depots:
            if d.id == depot_id:
                return d
        return None

    def _get_camp_mut(self, camp_id: str) -> ReliefCamp | None:
        for c in self.camps:
            if c.id == camp_id:
                return c
        return None

    def _get_vehicle_mut(self, vehicle_id: str) -> Vehicle | None:
        for v in self.vehicles:
            if v.id == vehicle_id:
                return v
        return None

    def _get_supplier_mut(self, supplier_id: str) -> Supplier | None:
        for s in self.suppliers:
            if s.id == supplier_id:
                return s
        return None

    def get_supplier(self, supplier_id: str) -> Supplier | None:
        """Return a thread-safe deep copy of a regional supplier."""
        with self._lock:
            sup = self._get_supplier_mut(supplier_id)
            return sup.model_copy(deep=True) if sup is not None else None

    def get_depot(self, depot_id: str) -> Depot | None:
        """Return a thread-safe deep copy of the depot."""
        with self._lock:
            depot = self._get_depot_mut(depot_id)
            return depot.model_copy(deep=True) if depot is not None else None

    def get_camp(self, camp_id: str) -> ReliefCamp | None:
        """Return a thread-safe deep copy of the relief camp."""
        with self._lock:
            camp = self._get_camp_mut(camp_id)
            return camp.model_copy(deep=True) if camp is not None else None

    def get_vehicle(self, vehicle_id: str) -> Vehicle | None:
        """Return a thread-safe deep copy of the fleet vehicle."""
        with self._lock:
            vehicle = self._get_vehicle_mut(vehicle_id)
            return vehicle.model_copy(deep=True) if vehicle is not None else None

    def set_weather(self, weather: WeatherTelemetry) -> None:
        """Update meteorological telemetry safely inside the engine lock."""
        with self._lock:
            self.weather = weather.model_copy(deep=True)

    def find_nearest_open_node(self, lat: float, lng: float) -> str:
        """Return the graph node ID closest to the given coordinates."""
        with self._lock:
            best_id = self.nodes[0].id
            best_dist = float("inf")
            for node in self.nodes:
                dist = (node.lat - lat) ** 2 + (node.lng - lng) ** 2
                if dist < best_dist:
                    best_dist = dist
                    best_id = node.id
            return best_id

    def _trigger_flash_flood(self) -> tuple[list[str], list[str], list[str]]:
        affected_edges: list[str] = []
        for edge in self.edges:
            if edge.is_low_lying:
                edge.status = RoadStatus.FLOODED
                edge.flood_risk_level = max(edge.flood_risk_level, 9)
                affected_edges.append(edge.id)

        self.weather = WeatherTelemetry(
            region="Hyderabad & Musi River Basin",
            severity_score=9,
            rainfall_mm_hr=104.5,
            wind_kph=56.0,
            flood_warning=True,
            advisory=(
                "RED ALERT: Flash flood surge across Musi River basin. "
                "Low-lying causeways and riverfront links inundated."
            ),
        )
        flooded_set = set(affected_edges)
        affected_vehicles = [
            v.id
            for v in self.vehicles
            if v.status == VehicleStatus.EN_ROUTE and (set(v.route_edge_ids) & flooded_set)
        ]
        for v in self.vehicles:
            if v.id in affected_vehicles:
                v.status = VehicleStatus.REROUTING

        self._append_log(
            f"FLASH_FLOOD triggered: {len(affected_edges)} low-lying river segments marked FLOODED; weather severity spiked to 9/10."
        )
        return affected_edges, affected_vehicles, []

    def _trigger_bridge_collapse(self) -> tuple[list[str], list[str], list[str]]:
        affected_edges: list[str] = []
        for edge in self.edges:
            if edge.is_primary_arterial:
                edge.status = RoadStatus.BLOCKED
                affected_edges.append(edge.id)

        blocked_set = set(affected_edges)
        affected_vehicles: list[str] = []
        for vehicle in self.vehicles:
            if vehicle.status in (VehicleStatus.EN_ROUTE, VehicleStatus.REROUTING) and (
                set(vehicle.route_edge_ids) & blocked_set
            ):
                vehicle.status = VehicleStatus.REROUTING
                affected_vehicles.append(vehicle.id)

        self._append_log(
            f"BRIDGE_COLLAPSE triggered: arterial segments {', '.join(affected_edges)} BLOCKED. "
            f"{len(affected_vehicles)} active convoy(s) flagged for mid-journey diversion."
        )
        return affected_edges, affected_vehicles, []

    def _trigger_camp_surge(self) -> tuple[list[str], list[str], list[str]]:
        sec_depot = self._get_depot_mut("DEP-SEC")
        if sec_depot is not None:
            sec_depot.inventory.trauma_kits = 0
            sec_depot.inventory.water_liters = min(sec_depot.inventory.water_liters, 1200)

        surge_specs = {
            "CAMP-MUSI": (700, 7500, 4200, 24, "SURGE ALERT: Mass casualty inflow; trauma kit & water surge."),
            "CAMP-NAG": (650, 6800, 3800, 20, "SURGE ALERT: Secondary evacuation wave; split fulfillment required."),
        }
        affected_camps: list[str] = []
        for camp in self.camps:
            spec = surge_specs.get(camp.id)
            if spec is None:
                continue
            trauma, water, food, gens, notes = spec
            camp.severity = CampSeverity.CRITICAL
            camp.demands.trauma_kits += trauma
            camp.demands.water_liters += water
            camp.demands.food_rations += food
            camp.demands.portable_generators += gens
            camp.notes = notes
            affected_camps.append(camp.id)

        self._append_log(
            "CAMP_SURGE_AND_STOCKOUT triggered: Secunderabad Depot trauma_kits depleted to 0; CAMP-MUSI & CAMP-NAG demands spiked."
        )
        return [], [], affected_camps

    def trigger_disruption(self, disruption_type: DisruptionType) -> dict[str, object]:
        """Mutate live world state for one of the 3 emergency scenario triggers."""
        with self._lock:
            self.active_disruption = disruption_type.value
            handlers = {
                DisruptionType.FLASH_FLOOD: self._trigger_flash_flood,
                DisruptionType.BRIDGE_COLLAPSE: self._trigger_bridge_collapse,
                DisruptionType.CAMP_SURGE_AND_STOCKOUT: self._trigger_camp_surge,
            }
            edges, vehicles, camps = handlers[disruption_type]()
            return {
                "disruption_type": disruption_type.value,
                "affected_edges": edges,
                "affected_vehicles": vehicles,
                "affected_camps": camps,
            }

    def _cap_bundle(
        self,
        depot: Depot,
        requested: SupplyBundle,
        max_payload_kg: float,
    ) -> SupplyBundle:
        """Cap requested supply bundle to depot available inventory and vehicle payload."""
        capped = SupplyBundle(
            water_liters=min(requested.water_liters, depot.inventory.water_liters),
            trauma_kits=min(requested.trauma_kits, depot.inventory.trauma_kits),
            food_rations=min(requested.food_rations, depot.inventory.food_rations),
            portable_generators=min(
                requested.portable_generators, depot.inventory.portable_generators
            ),
        )
        weight = capped.total_weight_kg()
        if weight > max_payload_kg and weight > 0:
            scale = (max_payload_kg * 0.98) / weight
            capped = SupplyBundle(
                water_liters=int(capped.water_liters * scale),
                trauma_kits=int(capped.trauma_kits * scale),
                food_rations=int(capped.food_rations * scale),
                portable_generators=int(capped.portable_generators * scale),
            )
        return capped

    def clamp_and_deduct_inventory(
        self,
        depot_id: str,
        requested: SupplyBundle,
        max_payload_kg: float,
    ) -> SupplyBundle:
        """Strictly cap allocation to available depot inventory and deduct immediately."""
        with self._lock:
            depot = self._get_depot_mut(depot_id)
            if depot is None:
                return SupplyBundle()

            capped = self._cap_bundle(depot, requested, max_payload_kg)
            depot.inventory.water_liters = max(0, depot.inventory.water_liters - capped.water_liters)
            depot.inventory.trauma_kits = max(0, depot.inventory.trauma_kits - capped.trauma_kits)
            depot.inventory.food_rations = max(0, depot.inventory.food_rations - capped.food_rations)
            depot.inventory.portable_generators = max(
                0, depot.inventory.portable_generators - capped.portable_generators
            )
            return capped

    def reserve_inventory(
        self,
        depot_id: str,
        requested: SupplyBundle,
        max_payload_kg: float,
    ) -> SupplyBundle:
        """Move capped quantities from depot.inventory to depot.reserved pending approval."""
        with self._lock:
            depot = self._get_depot_mut(depot_id)
            if depot is None:
                return SupplyBundle()

            capped = self._cap_bundle(depot, requested, max_payload_kg)
            depot.inventory.water_liters = max(0, depot.inventory.water_liters - capped.water_liters)
            depot.inventory.trauma_kits = max(0, depot.inventory.trauma_kits - capped.trauma_kits)
            depot.inventory.food_rations = max(0, depot.inventory.food_rations - capped.food_rations)
            depot.inventory.portable_generators = max(
                0, depot.inventory.portable_generators - capped.portable_generators
            )

            depot.reserved.water_liters += capped.water_liters
            depot.reserved.trauma_kits += capped.trauma_kits
            depot.reserved.food_rations += capped.food_rations
            depot.reserved.portable_generators += capped.portable_generators
            return capped

    def _commit_reserved_inventory(
        self,
        depot_id: str,
        cargo: SupplyBundle,
        camp_id: str,
    ) -> None:
        """Commit reserved depot stock and credit camp fulfillment on approval/override."""
        depot = self._get_depot_mut(depot_id)
        if depot is not None:
            depot.reserved.water_liters = max(0, depot.reserved.water_liters - cargo.water_liters)
            depot.reserved.trauma_kits = max(0, depot.reserved.trauma_kits - cargo.trauma_kits)
            depot.reserved.food_rations = max(0, depot.reserved.food_rations - cargo.food_rations)
            depot.reserved.portable_generators = max(
                0, depot.reserved.portable_generators - cargo.portable_generators
            )
        camp = self._get_camp_mut(camp_id)
        if camp is not None:
            camp.fulfilled.water_liters += cargo.water_liters
            camp.fulfilled.trauma_kits += cargo.trauma_kits
            camp.fulfilled.food_rations += cargo.food_rations
            camp.fulfilled.portable_generators += cargo.portable_generators

    def _release_inventory(
        self,
        depot_id: str,
        cargo: SupplyBundle,
        camp_id: str,
        was_committed: bool,
    ) -> None:
        """Return stock to depot.inventory and un-credit camp fulfillment on rejection."""
        depot = self._get_depot_mut(depot_id)
        if depot is not None:
            if not was_committed:
                depot.reserved.water_liters = max(0, depot.reserved.water_liters - cargo.water_liters)
                depot.reserved.trauma_kits = max(0, depot.reserved.trauma_kits - cargo.trauma_kits)
                depot.reserved.food_rations = max(0, depot.reserved.food_rations - cargo.food_rations)
                depot.reserved.portable_generators = max(
                    0, depot.reserved.portable_generators - cargo.portable_generators
                )
            depot.inventory.water_liters += cargo.water_liters
            depot.inventory.trauma_kits += cargo.trauma_kits
            depot.inventory.food_rations += cargo.food_rations
            depot.inventory.portable_generators += cargo.portable_generators

        if was_committed:
            camp = self._get_camp_mut(camp_id)
            if camp is not None:
                camp.fulfilled.water_liters = max(0, camp.fulfilled.water_liters - cargo.water_liters)
                camp.fulfilled.trauma_kits = max(0, camp.fulfilled.trauma_kits - cargo.trauma_kits)
                camp.fulfilled.food_rations = max(0, camp.fulfilled.food_rations - cargo.food_rations)
                camp.fulfilled.portable_generators = max(
                    0, camp.fulfilled.portable_generators - cargo.portable_generators
                )

    def _apply_single_dispatch_order(
        self,
        order: DispatchOrder,
        graph: RoadGraph,
        blocked_ids: set[str],
    ) -> DispatchOrder | None:
        vehicle = self._get_vehicle_mut(order.vehicle_id)
        camp = self._get_camp_mut(order.camp_id)
        depot = self._get_depot_mut(order.depot_id)
        if vehicle is None or camp is None or depot is None:
            return None

        is_reroute = (
            vehicle.status == VehicleStatus.REROUTING
            and vehicle.assigned_camp_id == order.camp_id
            and vehicle.cargo.total_units() > 0
        )

        if set(order.primary_route.edge_ids) & blocked_ids:
            route_start = vehicle.current_node_id if is_reroute else depot.node_id
            safe_primary, safe_backup = graph.find_primary_and_backup_routes(
                route_start,
                camp.node_id,
                weather_severity=self.weather.severity_score,
            )
            if safe_primary is None:
                return None
            order.primary_route = safe_primary
            order.backup_route = safe_backup
            order.route_risk_score = safe_primary.route_risk_score

        needs_approval = order.route_risk_score > HUMAN_APPROVAL_RISK_THRESHOLD
        if is_reroute:
            order.stock_committed = True
            actual_cargo: SupplyBundle | None = vehicle.cargo.model_copy()
        else:
            actual_cargo = self._allocate_order_cargo(
                order, vehicle.max_payload_kg, needs_approval=needs_approval
            )
        if actual_cargo is None:
            return None

        order.cargo = actual_cargo
        order.cargo_weight_kg = actual_cargo.total_weight_kg()
        order.requires_human_approval = needs_approval
        order.approval_status = (
            DispatchApprovalStatus.REQUIRES_HUMAN_APPROVAL
            if needs_approval
            else DispatchApprovalStatus.APPROVED
        )
        vehicle.status = VehicleStatus.REROUTING if needs_approval else VehicleStatus.EN_ROUTE
        vehicle.assigned_camp_id = camp.id
        vehicle.cargo = actual_cargo
        vehicle.current_load_kg = actual_cargo.total_weight_kg()
        vehicle.route_coordinates = list(order.primary_route.coordinates)
        vehicle.route_edge_ids = list(order.primary_route.edge_ids)
        vehicle.eta_minutes = order.primary_route.eta_minutes
        vehicle.route_risk_score = order.route_risk_score
        if not is_reroute:
            vehicle.current_node_id = depot.node_id
            vehicle.progress_pct = 0.0 if needs_approval else 10.0
            lat, lng = _interpolate_polyline(vehicle.route_coordinates, vehicle.progress_pct)
            vehicle.lat = lat
            vehicle.lng = lng
            vehicle.position = [lat, lng]
        return order

    def _allocate_order_cargo(
        self,
        order: DispatchOrder,
        max_payload_kg: float,
        *,
        needs_approval: bool,
    ) -> SupplyBundle | None:
        """Reserve inventory for human-review dispatches or deduct/commit immediately."""
        camp = self._get_camp_mut(order.camp_id)
        if needs_approval:
            reserved = self.reserve_inventory(order.depot_id, order.cargo, max_payload_kg)
            order.stock_committed = False
            return None if reserved.is_empty() else reserved
        deducted = self.clamp_and_deduct_inventory(order.depot_id, order.cargo, max_payload_kg)
        if deducted.is_empty():
            return None
        if camp is not None:
            camp.fulfilled.water_liters += deducted.water_liters
            camp.fulfilled.trauma_kits += deducted.trauma_kits
            camp.fulfilled.food_rations += deducted.food_rations
            camp.fulfilled.portable_generators += deducted.portable_generators
        order.stock_committed = True
        return deducted

    def apply_dispatch_plan(
        self,
        orders: list[DispatchOrder],
        swarm_latency_ms: int,
    ) -> list[DispatchOrder]:
        """Apply validated dispatch orders to vehicles and camps without negative stock."""
        with self._lock:
            self.last_swarm_latency_ms = max(1, int(swarm_latency_ms))
            graph = self.get_graph()
            blocked_ids = {e.id for e in self.edges if e.status == RoadStatus.BLOCKED}
            reassigned_vehicles = {o.vehicle_id for o in orders}
            preserved_dispatches = [
                d
                for d in self.dispatches
                if d.vehicle_id not in reassigned_vehicles
                and d.approval_status
                not in (DispatchApprovalStatus.EXECUTED, DispatchApprovalStatus.REJECTED)
            ]

            applied = [
                done
                for order in orders
                if (done := self._apply_single_dispatch_order(order, graph, blocked_ids)) is not None
            ]
            self.dispatches = applied + preserved_dispatches
            if applied:
                self._append_log(
                    f"Swarm Coordinator dispatched/rerouted {len(applied)} convoy order(s) in {self.last_swarm_latency_ms} ms."
                )
            return [o.model_copy(deep=True) for o in applied]

    def approve_dispatch(self, dispatch_id: str) -> DispatchOrder | None:
        """Human operator approves a high-risk dispatch order and commits reserved stock."""
        with self._lock:
            for order in self.dispatches:
                if order.dispatch_id == dispatch_id:
                    if order.approval_status == DispatchApprovalStatus.REJECTED:
                        return None
                    if not order.stock_committed:
                        self._commit_reserved_inventory(
                            depot_id=order.depot_id,
                            cargo=order.cargo,
                            camp_id=order.camp_id,
                        )
                        order.stock_committed = True
                    order.approval_status = DispatchApprovalStatus.APPROVED
                    order.requires_human_approval = False
                    vehicle = self._get_vehicle_mut(order.vehicle_id)
                    if vehicle is not None:
                        vehicle.status = VehicleStatus.EN_ROUTE
                    self._append_log(
                        f"Human operator APPROVED dispatch {dispatch_id} ({order.vehicle_id} -> {order.camp_name})."
                    )
                    return order.model_copy(deep=True)
            return None

    def override_dispatch_route(self, dispatch_id: str) -> DispatchOrder | None:
        """Human operator overrides primary route with safer backup corridor and commits stock."""
        with self._lock:
            graph = self.get_graph()
            for order in self.dispatches:
                if order.dispatch_id != dispatch_id:
                    continue
                if order.approval_status == DispatchApprovalStatus.REJECTED:
                    return None

                if not order.stock_committed:
                    self._commit_reserved_inventory(
                        depot_id=order.depot_id,
                        cargo=order.cargo,
                        camp_id=order.camp_id,
                    )
                    order.stock_committed = True

                vehicle = self._get_vehicle_mut(order.vehicle_id)
                camp = self._get_camp_mut(order.camp_id)
                chosen: RouteOption | None = order.backup_route

                if chosen is None and vehicle is not None and camp is not None:
                    _, chosen = graph.find_primary_and_backup_routes(
                        vehicle.current_node_id,
                        camp.node_id,
                        weather_severity=self.weather.severity_score,
                    )

                if chosen is not None:
                    old_route = order.primary_route
                    order.primary_route = chosen
                    order.backup_route = old_route
                    order.route_risk_score = chosen.route_risk_score
                    order.rationale = (
                        f"[HUMAN OVERRIDE] Operator switched {order.vehicle_id} to backup "
                        f"corridor ({' -> '.join(chosen.node_ids)}), risk {chosen.route_risk_score}/10."
                    )

                order.approval_status = DispatchApprovalStatus.OVERRIDDEN
                order.requires_human_approval = False

                if vehicle is not None:
                    vehicle.status = VehicleStatus.EN_ROUTE
                    vehicle.route_coordinates = list(order.primary_route.coordinates)
                    vehicle.route_edge_ids = list(order.primary_route.edge_ids)
                    vehicle.eta_minutes = order.primary_route.eta_minutes
                    vehicle.route_risk_score = order.primary_route.route_risk_score
                    vehicle.progress_pct = max(vehicle.progress_pct, 12.0)
                    lat, lng = _interpolate_polyline(vehicle.route_coordinates, vehicle.progress_pct)
                    vehicle.lat = lat
                    vehicle.lng = lng
                    vehicle.position = [lat, lng]

                self._append_log(
                    f"Human operator OVERRODE route for {dispatch_id} ({order.vehicle_id} -> {order.camp_name})."
                )
                return order.model_copy(deep=True)
            return None

    def reject_dispatch(self, dispatch_id: str) -> DispatchOrder | None:
        """Human operator rejects a dispatch: releases stock, un-credits camp, frees vehicle."""
        with self._lock:
            for order in self.dispatches:
                if order.dispatch_id != dispatch_id:
                    continue
                if order.approval_status == DispatchApprovalStatus.REJECTED:
                    return order.model_copy(deep=True)

                self._release_inventory(
                    depot_id=order.depot_id,
                    cargo=order.cargo,
                    camp_id=order.camp_id,
                    was_committed=order.stock_committed,
                )
                order.stock_committed = False
                order.requires_human_approval = False
                order.approval_status = DispatchApprovalStatus.REJECTED

                vehicle = self._get_vehicle_mut(order.vehicle_id)
                if vehicle is not None:
                    home_depot = self._get_depot_mut(vehicle.assigned_depot)
                    vehicle.status = VehicleStatus.IDLE
                    vehicle.assigned_camp_id = None
                    vehicle.cargo = SupplyBundle()
                    vehicle.current_load_kg = 0.0
                    vehicle.route_coordinates = []
                    vehicle.route_edge_ids = []
                    vehicle.eta_minutes = 0.0
                    vehicle.route_risk_score = 1.0
                    vehicle.progress_pct = 0.0
                    if home_depot is not None:
                        vehicle.current_node_id = home_depot.node_id
                        vehicle.lat = home_depot.lat
                        vehicle.lng = home_depot.lng
                        vehicle.position = [home_depot.lat, home_depot.lng]

                self._append_log(
                    f"Human operator REJECTED dispatch {dispatch_id} ({order.vehicle_id} -> {order.camp_name}); "
                    f"stock released and vehicle returned IDLE."
                )
                return order.model_copy(deep=True)
            return None

    def place_procurement_orders(
        self,
        orders: list[ProcurementOrder],
    ) -> list[ProcurementOrder]:
        """Reserve supplier stock and register procurement orders without negative inventory."""
        with self._lock:
            placed: list[ProcurementOrder] = []
            for order in orders:
                sup = self._get_supplier_mut(order.supplier_id)
                if sup is None:
                    continue

                capped = SupplyBundle(
                    water_liters=min(order.items.water_liters, sup.catalogue.water_liters),
                    trauma_kits=min(order.items.trauma_kits, sup.catalogue.trauma_kits),
                    food_rations=min(order.items.food_rations, sup.catalogue.food_rations),
                    portable_generators=min(
                        order.items.portable_generators, sup.catalogue.portable_generators
                    ),
                )
                if capped.is_empty():
                    continue

                sup.catalogue.water_liters = max(0, sup.catalogue.water_liters - capped.water_liters)
                sup.catalogue.trauma_kits = max(0, sup.catalogue.trauma_kits - capped.trauma_kits)
                sup.catalogue.food_rations = max(0, sup.catalogue.food_rations - capped.food_rations)
                sup.catalogue.portable_generators = max(
                    0, sup.catalogue.portable_generators - capped.portable_generators
                )

                order.items = capped
                order.quantity = capped.total_units()
                order.status = ProcurementStatus.PLACED
                order.progress_pct = 0.0
                self.procurement_orders.insert(0, order)
                placed.append(order)

            if placed:
                self._append_log(
                    f"Placed {len(placed)} supplier procurement order(s) to replenish emergency shortfalls."
                )
            return [p.model_copy(deep=True) for p in placed]

    def _credit_procurement_receipt(self, order: ProcurementOrder) -> None:
        """Credit received procurement items to destination depot or camp."""
        if order.destination_type == "DEPOT":
            depot = self._get_depot_mut(order.destination_id)
            if depot is not None:
                depot.inventory.water_liters += order.items.water_liters
                depot.inventory.trauma_kits += order.items.trauma_kits
                depot.inventory.food_rations += order.items.food_rations
                depot.inventory.portable_generators += order.items.portable_generators
        else:
            camp = self._get_camp_mut(order.destination_id)
            if camp is not None:
                camp.fulfilled.water_liters += order.items.water_liters
                camp.fulfilled.trauma_kits += order.items.trauma_kits
                camp.fulfilled.food_rations += order.items.food_rations
                camp.fulfilled.portable_generators += order.items.portable_generators

    def _advance_single_vehicle(self, vehicle: Vehicle, step_pct: float) -> None:
        """Advance an EN_ROUTE vehicle along its route and mark delivery when progress reaches 100%."""
        if vehicle.status != VehicleStatus.EN_ROUTE or not vehicle.route_coordinates:
            return
        vehicle.progress_pct = min(FULL_PROGRESS_PCT, vehicle.progress_pct + step_pct)
        lat, lng = _interpolate_polyline(vehicle.route_coordinates, vehicle.progress_pct)
        vehicle.lat = lat
        vehicle.lng = lng
        vehicle.position = [lat, lng]
        remaining_ratio = max(0.0, (FULL_PROGRESS_PCT - vehicle.progress_pct) / FULL_PROGRESS_PCT)
        vehicle.eta_minutes = round(max(0.0, vehicle.eta_minutes * remaining_ratio), 1)
        if vehicle.progress_pct < FULL_PROGRESS_PCT:
            return

        vehicle.status = VehicleStatus.DELIVERED
        vehicle.eta_minutes = 0.0
        if vehicle.assigned_camp_id:
            vehicle.current_node_id = vehicle.assigned_camp_id
        for order in self.dispatches:
            if order.vehicle_id == vehicle.id and order.approval_status in (
                DispatchApprovalStatus.APPROVED,
                DispatchApprovalStatus.OVERRIDDEN,
            ):
                order.approval_status = DispatchApprovalStatus.EXECUTED
        self._append_log(
            f"{vehicle.id} completed relief delivery to {vehicle.assigned_camp_id}."
        )

    def _advance_procurement_orders(self, step_pct: float) -> None:
        """Advance PLACED/IN_TRANSIT supplier shipments and credit destination depots upon arrival."""
        proc_step = max(25.0, step_pct * 2.0)
        for p_order in self.procurement_orders:
            if p_order.status in (ProcurementStatus.RECEIVED, ProcurementStatus.CANCELLED):
                continue
            p_order.progress_pct = min(FULL_PROGRESS_PCT, p_order.progress_pct + proc_step)
            if p_order.progress_pct >= FULL_PROGRESS_PCT:
                p_order.status = ProcurementStatus.RECEIVED
                p_order.eta_minutes = 0.0
                self._credit_procurement_receipt(p_order)
                self._append_log(
                    f"Procurement {p_order.order_id} RECEIVED from {p_order.supplier_name} at "
                    f"{p_order.destination_name} (+{p_order.quantity} units)."
                )
            else:
                p_order.status = ProcurementStatus.IN_TRANSIT
                remaining_pct = FULL_PROGRESS_PCT - p_order.progress_pct
                p_order.eta_minutes = round(
                    max(0.0, p_order.eta_minutes * (remaining_pct / FULL_PROGRESS_PCT)),
                    1,
                )

    def advance_fleet_tick(self, step_pct: float = 12.0) -> WorldSnapshot:
        """Advance EN_ROUTE vehicles and active procurement orders along their timelines."""
        with self._lock:
            for vehicle in self.vehicles:
                self._advance_single_vehicle(vehicle, step_pct)
            self._advance_procurement_orders(step_pct)
            return self.get_snapshot()

    def compute_kpis(self) -> KpiMetrics:
        """Compute the 5 operational KPI cards."""
        with self._lock:
            active_orders = [
                d
                for d in self.dispatches
                if d.approval_status
                not in (DispatchApprovalStatus.EXECUTED, DispatchApprovalStatus.REJECTED)
            ]
            active_vehicles = [
                v
                for v in self.vehicles
                if v.status in (VehicleStatus.EN_ROUTE, VehicleStatus.REROUTING)
            ]

            avg_eta = (
                round(
                    sum(v.eta_minutes for v in active_vehicles) / len(active_vehicles),
                    1,
                )
                if active_vehicles
                else (
                    round(
                        sum(d.primary_route.eta_minutes for d in active_orders) / len(active_orders),
                        1,
                    )
                    if active_orders
                    else 0.0
                )
            )
            utilization = (
                round((len(active_vehicles) / len(self.vehicles)) * 100.0, 1)
                if self.vehicles
                else 0.0
            )
            hazard_edges = {
                e.id
                for e in self.edges
                if e.status in (RoadStatus.BLOCKED, RoadStatus.FLOODED)
            }
            avoided_set: set[str] = set()
            for order in active_orders:
                used = set(order.primary_route.edge_ids)
                for h_id in hazard_edges:
                    if h_id not in used:
                        avoided_set.add(h_id)
            blocked_avoided = len(avoided_set) if active_orders else len(hazard_edges)

            return KpiMetrics(
                active_relief_orders=len(active_orders),
                avg_delivery_eta_min=avg_eta,
                fleet_utilization_pct=utilization,
                blocked_hazards_avoided=blocked_avoided,
                swarm_decision_latency_ms=self.last_swarm_latency_ms,
            )

    def get_snapshot(self) -> WorldSnapshot:
        """Return an immutable snapshot of the entire simulation state."""
        with self._lock:
            return WorldSnapshot(
                timestamp=self._now_iso(),
                active_disruption=self.active_disruption,
                weather=self.weather.model_copy(),
                depots=[d.model_copy(deep=True) for d in self.depots],
                suppliers=[s.model_copy(deep=True) for s in self.suppliers],
                vehicles=[v.model_copy(deep=True) for v in self.vehicles],
                camps=[c.model_copy(deep=True) for c in self.camps],
                nodes=[n.model_copy(deep=True) for n in self.nodes],
                edges=[e.model_copy(deep=True) for e in self.edges],
                dispatches=[d.model_copy(deep=True) for d in self.dispatches],
                procurement_orders=[p.model_copy(deep=True) for p in self.procurement_orders],
                kpis=self.compute_kpis(),
                event_log=list(self.event_log),
            )
