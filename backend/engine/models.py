"""Pydantic v2 domain models for AegisSwarm simulation and logistics engine."""

from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, model_validator

SUPPLY_WEIGHT_KG: dict[str, float] = {
    "water_liters": 1.0,
    "trauma_kits": 4.5,
    "food_rations": 1.5,
    "portable_generators": 48.0,
}


class SupplyBundle(BaseModel):
    """Quantities of standard emergency relief supplies."""

    water_liters: int = Field(default=0, ge=0)
    trauma_kits: int = Field(default=0, ge=0)
    food_rations: int = Field(default=0, ge=0)
    portable_generators: int = Field(default=0, ge=0)

    def total_weight_kg(self) -> float:
        """Compute total cargo weight in kilograms."""
        return round(
            self.water_liters * SUPPLY_WEIGHT_KG["water_liters"]
            + self.trauma_kits * SUPPLY_WEIGHT_KG["trauma_kits"]
            + self.food_rations * SUPPLY_WEIGHT_KG["food_rations"]
            + self.portable_generators * SUPPLY_WEIGHT_KG["portable_generators"],
            2,
        )

    def total_units(self) -> int:
        """Return total unit count across all four supply categories."""
        return (
            self.water_liters
            + self.trauma_kits
            + self.food_rations
            + self.portable_generators
        )

    def is_empty(self) -> bool:
        """Return True when every supply quantity is zero."""
        return self.total_units() == 0

    def as_dict(self) -> dict[str, int]:
        """Return plain dictionary of supply quantities."""
        return {
            "water_liters": self.water_liters,
            "trauma_kits": self.trauma_kits,
            "food_rations": self.food_rations,
            "portable_generators": self.portable_generators,
        }


class Depot(BaseModel):
    """Regional emergency supply depot with live and reserved inventory."""

    id: str
    name: str
    region: str
    node_id: str
    lat: float
    lng: float
    inventory: SupplyBundle
    reserved: SupplyBundle = Field(default_factory=SupplyBundle)
    initial_inventory: SupplyBundle


class VehicleStatus(str, Enum):
    """Operational lifecycle state for relief fleet vehicles."""

    IDLE = "IDLE"
    EN_ROUTE = "EN_ROUTE"
    REROUTING = "REROUTING"
    DELIVERED = "DELIVERED"


class Vehicle(BaseModel):
    """Relief fleet truck/van with live telemetry and payload constraints."""

    id: str
    name: str
    vehicle_type: str
    lat: float
    lng: float
    position: list[float] = Field(default_factory=list)
    max_payload_kg: float = Field(gt=0)
    current_load_kg: float = Field(default=0.0, ge=0)
    fuel_range_km: float = Field(gt=0)
    assigned_depot: str
    current_node_id: str
    status: VehicleStatus = VehicleStatus.IDLE
    assigned_camp_id: str | None = None
    cargo: SupplyBundle = Field(default_factory=SupplyBundle)
    route_coordinates: list[list[float]] = Field(default_factory=list)
    route_edge_ids: list[str] = Field(default_factory=list)
    eta_minutes: float = Field(default=0.0, ge=0)
    route_risk_score: float = Field(default=1.0, ge=1.0, le=10.0)
    progress_pct: float = Field(default=0.0, ge=0.0, le=100.0)

    @model_validator(mode="after")
    def sync_position(self) -> "Vehicle":
        """Ensure position [lat, lng] stays synchronized with lat/lng fields."""
        self.position = [round(self.lat, 6), round(self.lng, 6)]
        return self


class CampSeverity(str, Enum):
    """Triage severity priority for disaster relief camps."""

    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MODERATE = "MODERATE"


class ReliefCamp(BaseModel):
    """Disaster relief camp with demand profile and fulfillment tracking."""

    id: str
    name: str
    region: str
    node_id: str
    lat: float
    lng: float
    severity: CampSeverity
    population: int = Field(gt=0)
    demands: SupplyBundle
    fulfilled: SupplyBundle = Field(default_factory=SupplyBundle)
    notes: str = ""

    def remaining_demands(self) -> SupplyBundle:
        """Compute unfulfilled demand quantities clamped to zero."""
        return SupplyBundle(
            water_liters=max(0, self.demands.water_liters - self.fulfilled.water_liters),
            trauma_kits=max(0, self.demands.trauma_kits - self.fulfilled.trauma_kits),
            food_rations=max(0, self.demands.food_rations - self.fulfilled.food_rations),
            portable_generators=max(
                0,
                self.demands.portable_generators - self.fulfilled.portable_generators,
            ),
        )


class RoadStatus(str, Enum):
    """Passability state for road network segments."""

    OPEN = "OPEN"
    FLOODED = "FLOODED"
    BLOCKED = "BLOCKED"


class RoadNode(BaseModel):
    """Graph vertex representing a depot, camp, supplier, or highway junction."""

    id: str
    name: str
    node_type: Literal["DEPOT", "CAMP", "JUNCTION", "SUPPLIER"]
    lat: float
    lng: float


class RoadEdge(BaseModel):
    """Bidirectional weighted road segment in the regional transport graph."""

    id: str
    name: str
    source: str
    target: str
    distance_km: float = Field(gt=0)
    base_time_min: float = Field(gt=0)
    flood_risk_level: int = Field(ge=1, le=10)
    status: RoadStatus = RoadStatus.OPEN
    is_low_lying: bool = False
    is_primary_arterial: bool = False
    coordinates: list[list[float]] = Field(default_factory=list)


class WeatherTelemetry(BaseModel):
    """Live meteorological and flood basin telemetry."""

    region: str = "Hyderabad & Telangana Corridor"
    severity_score: int = Field(default=3, ge=1, le=10)
    rainfall_mm_hr: float = Field(default=14.0, ge=0.0)
    wind_kph: float = Field(default=22.0, ge=0.0)
    flood_warning: bool = False
    advisory: str = "Light monsoon showers; arterial corridors passable."
    source: Literal["LIVE", "SIMULATED"] = "SIMULATED"


class DisruptionType(str, Enum):
    """Supported one-click live emergency triggers."""

    FLASH_FLOOD = "FLASH_FLOOD"
    BRIDGE_COLLAPSE = "BRIDGE_COLLAPSE"
    CAMP_SURGE_AND_STOCKOUT = "CAMP_SURGE_AND_STOCKOUT"


class DispatchApprovalStatus(str, Enum):
    """Human-in-the-loop governance status for generated dispatches."""

    APPROVED = "APPROVED"
    REQUIRES_HUMAN_APPROVAL = "REQUIRES_HUMAN_APPROVAL"
    OVERRIDDEN = "OVERRIDDEN"
    REJECTED = "REJECTED"
    EXECUTED = "EXECUTED"


class RouteOption(BaseModel):
    """Computed path through the road graph with risk and ETA metadata."""

    node_ids: list[str]
    edge_ids: list[str]
    coordinates: list[list[float]]
    distance_km: float = Field(ge=0)
    eta_minutes: float = Field(ge=0)
    route_risk_score: float = Field(ge=1.0, le=10.0)
    uses_flooded_segments: bool = False
    avoided_hazards: list[str] = Field(default_factory=list)


class DispatchOrder(BaseModel):
    """Coordinated vehicle dispatch order with rationale and governance flag."""

    dispatch_id: str
    vehicle_id: str
    depot_id: str
    depot_name: str
    camp_id: str
    camp_name: str
    cargo: SupplyBundle
    cargo_weight_kg: float = Field(ge=0)
    primary_route: RouteOption
    backup_route: RouteOption | None = None
    route_risk_score: float = Field(ge=1.0, le=10.0)
    requires_human_approval: bool
    approval_status: DispatchApprovalStatus
    stock_committed: bool = True
    alternatives_rejected: list[str] = Field(default_factory=list)
    rationale: str
    created_at: str


class Supplier(BaseModel):
    """Regional Telangana supplier with catalogue stock, lead times, and reliability."""

    id: str
    name: str
    region: str
    lat: float
    lng: float
    node_id: str
    catalogue: SupplyBundle
    unit_lead_time_min: dict[str, float] = Field(default_factory=dict)
    reliability: float = Field(ge=0.0, le=1.0)


class ProcurementStatus(str, Enum):
    """Lifecycle status for supplier procurement orders."""

    PLACED = "PLACED"
    IN_TRANSIT = "IN_TRANSIT"
    RECEIVED = "RECEIVED"
    CANCELLED = "CANCELLED"


class ProcurementOrder(BaseModel):
    """Automated procurement replenishment order from supplier to depot or camp."""

    order_id: str
    supplier_id: str
    supplier_name: str
    destination_id: str
    destination_name: str
    destination_type: Literal["DEPOT", "CAMP"] = "DEPOT"
    items: SupplyBundle
    quantity: int = Field(ge=0)
    eta_minutes: float = Field(ge=0)
    progress_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    status: ProcurementStatus = ProcurementStatus.PLACED
    rationale: str
    created_at: str


class KpiMetrics(BaseModel):
    """Operational KPI summary displayed in the dashboard command strip."""

    active_relief_orders: int = Field(ge=0)
    avg_delivery_eta_min: float = Field(ge=0)
    fleet_utilization_pct: float = Field(ge=0.0, le=100.0)
    blocked_hazards_avoided: int = Field(ge=0)
    swarm_decision_latency_ms: int = Field(ge=0)


class WorldSnapshot(BaseModel):
    """Complete serializable state of the emergency logistics simulation."""

    timestamp: str
    active_disruption: str | None = None
    weather: WeatherTelemetry
    depots: list[Depot]
    suppliers: list[Supplier] = Field(default_factory=list)
    vehicles: list[Vehicle]
    camps: list[ReliefCamp]
    nodes: list[RoadNode]
    edges: list[RoadEdge]
    dispatches: list[DispatchOrder]
    procurement_orders: list[ProcurementOrder] = Field(default_factory=list)
    kpis: KpiMetrics
    event_log: list[str] = Field(default_factory=list)
