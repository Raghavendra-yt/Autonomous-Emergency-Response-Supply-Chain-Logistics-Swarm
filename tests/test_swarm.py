"""Automated unit and integration test suite for AegisSwarm."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from backend.agents.fallback_solvers import (
    solve_coordinator_fallback,
    solve_fleet_fallback,
    solve_inventory_fallback,
    solve_routing_fallback,
    solve_sentinel_fallback,
)
from backend.agents.orchestrator import SwarmOrchestrator
from backend.agents.schemas import (
    CoordinatorOutput,
    FleetOutput,
    InventoryOutput,
    RoutingOutput,
    SentinelOutput,
)
from backend.engine.models import (
    DispatchApprovalStatus,
    DisruptionType,
    RoadStatus,
    SupplyBundle,
    VehicleStatus,
)
from backend.engine.simulator import SimulationEngine
from backend.main import create_app


def test_inventory_allocation_respects_depot_stock_caps() -> None:
    """Depot inventory must never go negative even under extreme surge or over-request."""
    engine = SimulationEngine()

    # Attempt to draw far beyond DEP-SEC stock and vehicle payload
    over_request = SupplyBundle(
        water_liters=999_999,
        trauma_kits=999_999,
        food_rations=999_999,
        portable_generators=99_999,
    )
    allocated = engine.clamp_and_deduct_inventory(
        depot_id="DEP-SEC",
        requested=over_request,
        max_payload_kg=3200.0,
    )
    assert allocated.total_weight_kg() <= 3200.0

    sec_depot = engine.get_depot("DEP-SEC")
    assert sec_depot is not None
    assert sec_depot.inventory.water_liters >= 0
    assert sec_depot.inventory.trauma_kits >= 0
    assert sec_depot.inventory.food_rations >= 0
    assert sec_depot.inventory.portable_generators >= 0

    # Trigger CAMP_SURGE_AND_STOCKOUT and verify multi-depot split fulfillment keeps stock >= 0
    engine.reset()
    engine.trigger_disruption(DisruptionType.CAMP_SURGE_AND_STOCKOUT)
    sec_after_stockout = engine.get_depot("DEP-SEC")
    assert sec_after_stockout is not None
    assert sec_after_stockout.inventory.trauma_kits == 0

    orchestrator = SwarmOrchestrator(engine=engine)
    result = orchestrator.run_swarm_cycle(
        trigger_reason="Test Camp Surge Stockout",
        force_fallback=True,
    )
    for depot in result.snapshot.depots:
        assert depot.inventory.water_liters >= 0
        assert depot.inventory.trauma_kits >= 0
        assert depot.inventory.food_rations >= 0
        assert depot.inventory.portable_generators >= 0

    inv_trace = result.agent_traces[1]
    assert inv_trace.role == "Inventory"
    assert inv_trace.structured_output["split_fulfillment_required"] is True


def test_safe_route_solver_never_uses_blocked_segments() -> None:
    """A* safe-routing solver must strictly exclude every BLOCKED road segment."""
    engine = SimulationEngine()
    engine.trigger_disruption(DisruptionType.BRIDGE_COLLAPSE)
    graph = engine.get_graph()

    blocked_ids = {
        e.id for e in engine.edges if e.status == RoadStatus.BLOCKED
    }
    assert "EDGE-SEC-CHD" in blocked_ids
    assert "EDGE-TKR-CHD" in blocked_ids

    primary, backup = graph.find_primary_and_backup_routes(
        start_node="JCT-TKR",
        end_node="CAMP-MUSI",
        weather_severity=engine.weather.severity_score,
    )
    assert primary is not None
    assert not (set(primary.edge_ids) & blocked_ids)
    if backup is not None:
        assert not (set(backup.edge_ids) & blocked_ids)

    # Also verify solver returns None if ALL edges attached to a node are BLOCKED
    for edge in engine.edges:
        if edge.source == "CAMP-PAT" or edge.target == "CAMP-PAT":
            edge.status = RoadStatus.BLOCKED
    isolated_graph = engine.get_graph()
    unreachable = isolated_graph.find_safe_route("DEP-HYD-N", "CAMP-PAT")
    assert unreachable is None


def test_all_five_agent_schemas_validate_mock_and_fallback_outputs() -> None:
    """All 5 agent Pydantic v2 schemas validate both fallback and mock LLM JSON."""
    engine = SimulationEngine()
    engine.trigger_disruption(DisruptionType.FLASH_FLOOD)

    sentinel = solve_sentinel_fallback(engine)
    inventory = solve_inventory_fallback(engine)
    fleet = solve_fleet_fallback(engine, inventory)
    routing = solve_routing_fallback(engine, sentinel, inventory, fleet)
    coordinator = solve_coordinator_fallback(
        engine, sentinel, inventory, fleet, routing, latency_ms=25
    )

    assert SentinelOutput.model_validate(sentinel.model_dump()) == sentinel
    assert InventoryOutput.model_validate(inventory.model_dump()) == inventory
    assert FleetOutput.model_validate(fleet.model_dump()) == fleet
    assert RoutingOutput.model_validate(routing.model_dump()) == routing
    assert CoordinatorOutput.model_validate(coordinator.model_dump()) == coordinator

    # Validate representative mock JSON payloads against all 5 schemas
    mock_sentinel_json = json.dumps(
        {
            "hazard_zones": [
                {
                    "zone_name": "Musi Basin",
                    "hazard_type": "FLASH_FLOOD",
                    "severity": 9,
                    "affected_edge_ids": ["EDGE-CHD-MUSI"],
                    "summary": "Severe basin flooding.",
                }
            ],
            "weather_severity_score": 9,
            "blocked_edge_ids": [],
            "flooded_edge_ids": ["EDGE-CHD-MUSI"],
            "advisory_summary": "Flash flood warning active.",
        }
    )
    assert SentinelOutput.model_validate_json(mock_sentinel_json).weather_severity_score == 9

    mock_inventory_json = json.dumps(
        {
            "allocations": [
                {
                    "camp_id": "CAMP-MUSI",
                    "camp_name": "Musi Riverfront Camp",
                    "depot_id": "DEP-SHM",
                    "depot_name": "Shamshabad Depot",
                    "water_liters": 1000,
                    "trauma_kits": 50,
                    "food_rations": 600,
                    "portable_generators": 2,
                    "estimated_weight_kg": 2221.0,
                    "priority_reason": "CRITICAL triage.",
                }
            ],
            "shortfalls": [],
            "split_fulfillment_required": False,
            "split_camps": [],
            "rationale": "Matched Shamshabad stock to Musi Camp.",
        }
    )
    assert len(InventoryOutput.model_validate_json(mock_inventory_json).allocations) == 1

    mock_fleet_json = json.dumps(
        {
            "ranked_vehicles": [
                {
                    "vehicle_id": "TRK-03",
                    "assigned_depot": "DEP-SHM",
                    "status": "IDLE",
                    "max_payload_kg": 6500.0,
                    "fuel_range_km": 480.0,
                    "readiness_score": 95.0,
                    "recommended_for_camp_id": "CAMP-MUSI",
                    "notes": "Heavy carrier staged at RGIA.",
                }
            ],
            "available_count": 4,
            "rerouting_count": 1,
            "rationale": "TRK-03 ranked highest for heavy payload.",
        }
    )
    assert FleetOutput.model_validate_json(mock_fleet_json).available_count == 4

    mock_routing_json = json.dumps(
        {
            "primary_route": {
                "node_ids": ["DEP-SHM", "JCT-SHM-ORR", "JCT-LBN", "CAMP-MUSI"],
                "edge_ids": ["EDGE-SHM-ORR", "EDGE-SHMORR-LBN", "EDGE-LBN-MUSI"],
                "coordinates": [[17.2403, 78.4294], [17.3720, 78.4985]],
                "distance_km": 26.0,
                "eta_minutes": 42.0,
                "route_risk_score": 7.4,
                "uses_flooded_segments": False,
            },
            "backup_route": None,
            "avoided_hazards": ["EDGE-CHD-MUSI"],
            "route_plans": [],
            "rationale": "Elevated ORR bypass selected.",
        }
    )
    assert RoutingOutput.model_validate_json(mock_routing_json).primary_route.route_risk_score == 7.4

    mock_coord_json = json.dumps(
        {
            "dispatches": [
                {
                    "vehicle_id": "TRK-03",
                    "depot_id": "DEP-SHM",
                    "camp_id": "CAMP-MUSI",
                    "water_liters": 1000,
                    "trauma_kits": 50,
                    "food_rations": 600,
                    "portable_generators": 2,
                    "route_risk_score": 7.4,
                    "requires_human_approval": True,
                    "approval_status": "REQUIRES_HUMAN_APPROVAL",
                    "alternatives_rejected": ["Direct Musi Causeway (FLOODED)"],
                    "rationale": "Elevated approach flagged for operator review due to risk > 7.",
                }
            ],
            "decision_rationale": "Prioritized CRITICAL Musi camp via ORR corridor.",
            "conflicts_resolved": ["Avoided flooded Musi riverfront links."],
            "swarm_latency_ms": 48,
            "requires_human_review_count": 1,
        }
    )
    parsed_coord = CoordinatorOutput.model_validate_json(mock_coord_json)
    assert parsed_coord.dispatches[0].approval_status == "REQUIRES_HUMAN_APPROVAL"


def test_end_to_end_dispatch_and_disruption_endpoints() -> None:
    """End-to-end API tests for dispatch, all 3 disruptions, and HITL approve/override."""
    app = create_app()
    client = TestClient(app)

    # 1. Health & initial state
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "healthy"

    state = client.get("/api/state")
    assert state.status_code == 200
    snap = state.json()["snapshot"]
    assert len(snap["depots"]) == 4
    assert len(snap["vehicles"]) == 6
    assert len(snap["camps"]) == 5

    # 2. Manual POST /api/swarm/dispatch
    dispatch_res = client.post("/api/swarm/dispatch", json={"force_fallback": True})
    assert dispatch_res.status_code == 200
    dispatch_body = dispatch_res.json()
    assert len(dispatch_body["agent_traces"]) == 5
    assert [step["role"] for step in dispatch_body["agent_traces"]] == [
        "Sentinel",
        "Inventory",
        "Fleet",
        "Router",
        "Coordinator",
    ]
    for step in dispatch_body["agent_traces"]:
        assert len(step["tools_called"]) >= 1

    # 3. BRIDGE_COLLAPSE triggers mid-journey diversion without using BLOCKED edges
    reset_res = client.post("/api/simulate/reset")
    assert reset_res.status_code == 200

    bridge_res = client.post(
        "/api/simulate/disruption",
        json={"disruption_type": "BRIDGE_COLLAPSE", "force_fallback": True},
    )
    assert bridge_res.status_code == 200
    bridge_body = bridge_res.json()
    assert bridge_body["disruption_event"]["disruption_type"] == "BRIDGE_COLLAPSE"
    blocked_edges = {
        e["id"] for e in bridge_body["snapshot"]["edges"] if e["status"] == "BLOCKED"
    }
    assert len(blocked_edges) >= 1
    for order in bridge_body["dispatches"]:
        assert not (set(order["primary_route"]["edge_ids"]) & blocked_edges)

    # 4. FLASH_FLOOD flags high-risk river basin dispatches for human approval and supports Approve/Override
    client.post("/api/simulate/reset")
    flood_res = client.post(
        "/api/simulate/disruption",
        json={"disruption_type": "FLASH_FLOOD", "force_fallback": True},
    )
    assert flood_res.status_code == 200
    flood_body = flood_res.json()
    assert flood_body["snapshot"]["weather"]["severity_score"] == 9
    assert len(flood_body["agent_traces"]) == 5

    high_risk_orders = [
        o for o in flood_body["snapshot"]["dispatches"] if o["route_risk_score"] > 7.0
    ]
    assert len(high_risk_orders) >= 1
    for order in high_risk_orders:
        assert order["requires_human_approval"] is True
        assert order["approval_status"] == DispatchApprovalStatus.REQUIRES_HUMAN_APPROVAL.value

    target_id = high_risk_orders[0]["dispatch_id"]
    approve_res = client.post(f"/api/dispatches/{target_id}/approve")
    assert approve_res.status_code == 200
    assert approve_res.json()["dispatch"]["approval_status"] == DispatchApprovalStatus.APPROVED.value

    if len(high_risk_orders) > 1:
        override_id = high_risk_orders[1]["dispatch_id"]
        override_res = client.post(f"/api/dispatches/{override_id}/override")
        assert override_res.status_code == 200
        assert (
            override_res.json()["dispatch"]["approval_status"]
            == DispatchApprovalStatus.OVERRIDDEN.value
        )

    # 5. CAMP_SURGE_AND_STOCKOUT triggers split fulfillment & non-negative depot stock
    client.post("/api/simulate/reset")
    surge_res = client.post(
        "/api/simulate/disruption",
        json={"disruption_type": "CAMP_SURGE_AND_STOCKOUT", "force_fallback": True},
    )
    assert surge_res.status_code == 200
    surge_body = surge_res.json()
    assert len(surge_body["agent_traces"]) == 5
    sec_depot = next(
        d for d in surge_body["snapshot"]["depots"] if d["id"] == "DEP-SEC"
    )
    assert sec_depot["inventory"]["trauma_kits"] == 0
    for d in surge_body["snapshot"]["depots"]:
        for qty in d["inventory"].values():
            assert qty >= 0

    # 6. Tick moves active EN_ROUTE vehicles forward
    tick_res = client.post("/api/simulate/tick", json={"step_pct": 15.0})
    assert tick_res.status_code == 200
    vehicles = tick_res.json()["snapshot"]["vehicles"]
    assert any(v["status"] in (VehicleStatus.EN_ROUTE.value, VehicleStatus.DELIVERED.value) for v in vehicles)


def test_gemini_runner_handles_structured_output_and_rate_limit_fallback() -> None:
    """Verify GeminiAgentRunner parses structured outputs and falls back cleanly on API errors."""
    from unittest.mock import MagicMock

    from backend.agents.gemini_runner import GeminiAgentRunner
    from backend.config import Settings

    settings = Settings(gemini_api_key="test-key-123")
    runner = GeminiAgentRunner(settings=settings)

    mock_sentinel = SentinelOutput(
        hazard_zones=[],
        weather_severity_score=4,
        blocked_edge_ids=[],
        flooded_edge_ids=[],
        advisory_summary="Mock Gemini structured sentinel check.",
    )

    # 1. Mocked live Gemini path (Function Calling turn -> Structured Output turn)
    tool_turn_resp = MagicMock()
    tool_turn_resp.text = "Weather is 4/10; all roads open."
    structured_turn_resp = MagicMock()
    structured_turn_resp.parsed = mock_sentinel
    structured_turn_resp.text = mock_sentinel.model_dump_json()

    mock_client = MagicMock()
    mock_client.models.generate_content.side_effect = [tool_turn_resp, structured_turn_resp]
    runner._client = mock_client

    out, mode, _ = runner.run_structured_agent(
        model_name="gemini-2.5-flash",
        system_instruction="Test",
        user_prompt="Check weather",
        tools=[],
        output_schema=SentinelOutput,
        fallback_fn=lambda: SentinelOutput(
            hazard_zones=[],
            weather_severity_score=1,
            blocked_edge_ids=[],
            flooded_edge_ids=[],
            advisory_summary="Fallback",
        ),
    )
    assert mode == "gemini"
    assert out.advisory_summary == "Mock Gemini structured sentinel check."

    # 2. Simulated 429 rate-limit error triggers seamless fallback without crashing
    mock_client.models.generate_content.side_effect = RuntimeError("429 RESOURCE_EXHAUSTED")
    fb_out, fb_mode, _ = runner.run_structured_agent(
        model_name="gemini-2.5-flash",
        system_instruction="Test",
        user_prompt="Check weather",
        tools=[],
        output_schema=SentinelOutput,
        fallback_fn=lambda: SentinelOutput(
            hazard_zones=[],
            weather_severity_score=2,
            blocked_edge_ids=[],
            flooded_edge_ids=[],
            advisory_summary="Rate-limit fallback succeeded.",
        ),
    )
    assert fb_mode == "fallback"
    assert fb_out.advisory_summary == "Rate-limit fallback succeeded."

