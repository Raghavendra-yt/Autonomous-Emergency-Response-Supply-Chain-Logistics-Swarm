"""Function-calling inspection tools bound to live SimulationEngine state."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from backend.engine.models import SupplyBundle
from backend.engine.simulator import SimulationEngine


class SwarmToolSuite:
    """Provides audited read-only inspection tools for Gemini Function Calling."""

    def __init__(self, engine: SimulationEngine) -> None:
        self.engine = engine

    def build_sentinel_tools(self, trace_log: list[str]) -> list[Callable[..., Any]]:
        """Tools for Weather & Hazard Sentinel Agent."""

        def get_weather_telemetry() -> dict[str, Any]:
            """Read live meteorological conditions, rainfall, wind, and flood alerts."""
            trace_log.append("get_weather_telemetry()")
            snap = self.engine.get_snapshot()
            return snap.weather.model_dump()

        def get_road_network_hazards() -> dict[str, Any]:
            """Inspect all road segments and report flooded, blocked, and high-risk edges."""
            trace_log.append("get_road_network_hazards()")
            snap = self.engine.get_snapshot()
            edges_info = [
                {
                    "id": e.id,
                    "name": e.name,
                    "source": e.source,
                    "target": e.target,
                    "status": e.status.value,
                    "flood_risk_level": e.flood_risk_level,
                    "is_low_lying": e.is_low_lying,
                    "is_primary_arterial": e.is_primary_arterial,
                }
                for e in snap.edges
            ]
            return {
                "active_disruption": snap.active_disruption,
                "total_edges": len(edges_info),
                "edges": edges_info,
            }

        return [get_weather_telemetry, get_road_network_hazards]

    def build_inventory_tools(self, trace_log: list[str]) -> list[Callable[..., Any]]:
        """Tools for Inventory & Supplier Matcher Agent."""

        def get_depot_inventories() -> list[dict[str, Any]]:
            """Retrieve live available supply stock for all 4 regional depots."""
            trace_log.append("get_depot_inventories()")
            snap = self.engine.get_snapshot()
            return [
                {
                    "depot_id": d.id,
                    "name": d.name,
                    "region": d.region,
                    "lat": d.lat,
                    "lng": d.lng,
                    "available_stock": d.inventory.as_dict(),
                }
                for d in snap.depots
            ]

        def get_camp_demands() -> list[dict[str, Any]]:
            """Retrieve severity priority and remaining unfulfilled demands for all 5 camps."""
            trace_log.append("get_camp_demands()")
            snap = self.engine.get_snapshot()
            return [
                {
                    "camp_id": c.id,
                    "name": c.name,
                    "severity": c.severity.value,
                    "population": c.population,
                    "lat": c.lat,
                    "lng": c.lng,
                    "remaining_demands": c.remaining_demands().as_dict(),
                    "notes": c.notes,
                }
                for c in snap.camps
            ]

        def get_supplier_catalogues() -> list[dict[str, Any]]:
            """Retrieve live regional supplier catalogues, lead times, and reliability scores."""
            trace_log.append("get_supplier_catalogues()")
            snap = self.engine.get_snapshot()
            return [
                {
                    "supplier_id": s.id,
                    "name": s.name,
                    "region": s.region,
                    "node_id": s.node_id,
                    "catalogue": s.catalogue.as_dict(),
                    "unit_lead_time_min": s.unit_lead_time_min,
                    "reliability": s.reliability,
                }
                for s in snap.suppliers
            ]

        return [get_depot_inventories, get_camp_demands, get_supplier_catalogues]

    def build_fleet_tools(self, trace_log: list[str]) -> list[Callable[..., Any]]:
        """Tools for Fleet & Telemetry Tracker Agent."""

        def get_fleet_telemetry() -> list[dict[str, Any]]:
            """Inspect live status, coordinates, payload cap, and fuel range of TRK-01..TRK-06."""
            trace_log.append("get_fleet_telemetry()")
            snap = self.engine.get_snapshot()
            return [
                {
                    "vehicle_id": v.id,
                    "name": v.name,
                    "status": v.status.value,
                    "assigned_depot": v.assigned_depot,
                    "current_node_id": v.current_node_id,
                    "position": v.position,
                    "max_payload_kg": v.max_payload_kg,
                    "current_load_kg": v.current_load_kg,
                    "fuel_range_km": v.fuel_range_km,
                    "assigned_camp_id": v.assigned_camp_id,
                }
                for v in snap.vehicles
            ]

        def get_depot_locations() -> list[dict[str, Any]]:
            """Retrieve coordinates and node IDs for regional depots."""
            trace_log.append("get_depot_locations()")
            snap = self.engine.get_snapshot()
            return [
                {"depot_id": d.id, "name": d.name, "node_id": d.node_id, "lat": d.lat, "lng": d.lng}
                for d in snap.depots
            ]

        return [get_fleet_telemetry, get_depot_locations]

    def build_routing_tools(self, trace_log: list[str]) -> list[Callable[..., Any]]:
        """Tools for Safe Route & Risk Optimizer Agent."""

        def compute_safe_route_between(
            start_node: str,
            end_node: str,
        ) -> dict[str, Any]:
            """Compute primary safe route and backup corridor between two graph nodes via A*."""
            trace_log.append(f"compute_safe_route_between({start_node}, {end_node})")
            snap = self.engine.get_snapshot()
            graph = self.engine.get_graph()
            primary, backup = graph.find_primary_and_backup_routes(
                start_node=start_node,
                end_node=end_node,
                weather_severity=snap.weather.severity_score,
            )
            return {
                "start_node": start_node,
                "end_node": end_node,
                "primary_route": primary.model_dump() if primary else None,
                "backup_route": backup.model_dump() if backup else None,
            }

        def get_road_segments_status() -> list[dict[str, Any]]:
            """List all road graph edges with current passability status and flood risk."""
            trace_log.append("get_road_segments_status()")
            snap = self.engine.get_snapshot()
            return [
                {
                    "edge_id": e.id,
                    "name": e.name,
                    "source": e.source,
                    "target": e.target,
                    "distance_km": e.distance_km,
                    "base_time_min": e.base_time_min,
                    "flood_risk_level": e.flood_risk_level,
                    "status": e.status.value,
                }
                for e in snap.edges
            ]

        return [compute_safe_route_between, get_road_segments_status]

    def build_coordinator_tools(self, trace_log: list[str]) -> list[Callable[..., Any]]:
        """Tools for Swarm Coordinator & Dispatcher Agent."""

        def get_world_operational_summary() -> dict[str, Any]:
            """Inspect aggregated weather, depot stock totals, camp priorities, and active orders."""
            trace_log.append("get_world_operational_summary()")
            snap = self.engine.get_snapshot()
            return {
                "active_disruption": snap.active_disruption,
                "weather_severity": snap.weather.severity_score,
                "depots": [
                    {"id": d.id, "stock": d.inventory.as_dict()} for d in snap.depots
                ],
                "camps": [
                    {
                        "id": c.id,
                        "severity": c.severity.value,
                        "remaining": c.remaining_demands().as_dict(),
                    }
                    for c in snap.camps
                ],
                "vehicles": [
                    {
                        "id": v.id,
                        "status": v.status.value,
                        "assigned_camp_id": v.assigned_camp_id,
                    }
                    for v in snap.vehicles
                ],
            }

        def validate_dispatch_constraints(
            depot_id: str,
            vehicle_id: str,
            camp_id: str,
            water_liters: int,
            trauma_kits: int,
            food_rations: int,
            portable_generators: int,
        ) -> dict[str, Any]:
            """Verify stock availability, vehicle payload capacity, and safe route feasibility."""
            trace_log.append(
                f"validate_dispatch_constraints({vehicle_id}, {depot_id}->{camp_id})"
            )
            depot = self.engine.get_depot(depot_id)
            vehicle = self.engine.get_vehicle(vehicle_id)
            camp = self.engine.get_camp(camp_id)
            if depot is None or vehicle is None or camp is None:
                return {"valid": False, "reason": "Invalid depot_id, vehicle_id, or camp_id."}

            requested_weight = SupplyBundle(
                water_liters=max(0, water_liters),
                trauma_kits=max(0, trauma_kits),
                food_rations=max(0, food_rations),
                portable_generators=max(0, portable_generators),
            ).total_weight_kg()
            stock_ok = (
                water_liters <= depot.inventory.water_liters
                and trauma_kits <= depot.inventory.trauma_kits
                and food_rations <= depot.inventory.food_rations
                and portable_generators <= depot.inventory.portable_generators
            )
            payload_ok = requested_weight <= vehicle.max_payload_kg
            graph = self.engine.get_graph()
            snap = self.engine.get_snapshot()
            route, _ = graph.find_primary_and_backup_routes(
                vehicle.current_node_id,
                camp.node_id,
                weather_severity=snap.weather.severity_score,
            )
            return {
                "valid": stock_ok and payload_ok and route is not None,
                "stock_ok": stock_ok,
                "payload_ok": payload_ok,
                "requested_weight_kg": round(requested_weight, 2),
                "max_payload_kg": vehicle.max_payload_kg,
                "route_available": route is not None,
                "route_risk_score": route.route_risk_score if route else 10.0,
            }

        return [get_world_operational_summary, validate_dispatch_constraints]
