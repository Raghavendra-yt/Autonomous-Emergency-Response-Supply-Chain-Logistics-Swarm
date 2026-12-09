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
    assert snap["kpis"]["swarm_decision_latency_ms"] == 0
    en_route_init = [v for v in snap["vehicles"] if v["status"] == VehicleStatus.EN_ROUTE.value]
    assert len(en_route_init) >= 2

    # 2. Manual POST /api/swarm/dispatch (honest fallback trace verification)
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
        assert step["inspection_mode"] == "deterministic_engine_read"
        assert step["tools_called"] == []
        assert len(step["engine_reads"]) >= 1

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
    runner = GeminiAgentRunner(settings=settings, retry_backoff_base_seconds=0.0)

    mock_sentinel = SentinelOutput(
        hazard_zones=[],
        weather_severity_score=4,
        blocked_edge_ids=[],
        flooded_edge_ids=[],
        advisory_summary="Mock Gemini structured sentinel check.",
    )

    def dummy_tool() -> dict[str, int]:
        return {"severity": 4}

    # 1. Mocked live Gemini path (combined call unsupported -> 2-phase Function Calling -> Structured Output)
    tool_turn_resp = MagicMock()
    tool_turn_resp.text = "Weather is 4/10; all roads open."
    structured_turn_resp = MagicMock()
    structured_turn_resp.parsed = mock_sentinel
    structured_turn_resp.text = mock_sentinel.model_dump_json()

    mock_client = MagicMock()
    mock_client.models.generate_content.side_effect = [
        RuntimeError("400 INVALID_ARGUMENT: unsupported"),
        tool_turn_resp,
        structured_turn_resp,
    ]
    runner._client = mock_client

    out, mode, _ = runner.run_structured_agent(
        model_name="gemini-2.5-flash",
        system_instruction="Test",
        user_prompt="Check weather",
        tools=[dummy_tool],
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

    # 1b. Mocked single-call combined tools + structured output path
    mock_client.models.generate_content.side_effect = [structured_turn_resp]
    out_single, mode_single, _ = runner.run_structured_agent(
        model_name="gemini-2.5-flash",
        system_instruction="Test",
        user_prompt="Check weather",
        tools=[dummy_tool],
        output_schema=SentinelOutput,
        fallback_fn=lambda: mock_sentinel,
    )
    assert mode_single == "gemini"
    assert out_single.weather_severity_score == 4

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


def test_continuous_risk_scoring_distinguishes_flooded_and_corridors() -> None:
    """Risk scoring must be continuous: flooded > dry, >=3 distinct values under FLASH_FLOOD, >7 triggers approval."""
    engine = SimulationEngine()
    dry_graph = engine.get_graph()
    dry_route = dry_graph.find_safe_route("DEP-SEC", "CAMP-MUSI", weather_severity=3)
    assert dry_route is not None

    # Force a route through flooded segments (block dry exits from JCT-CHD) to verify flooded > dry risk
    for edge in engine.edges:
        if edge.is_low_lying:
            edge.status = RoadStatus.FLOODED
            edge.flood_risk_level = 9
        elif edge.id in ("EDGE-TKR-CHD", "EDGE-SEC-CHD"):
            edge.status = RoadStatus.BLOCKED
    engine.weather.severity_score = 9
    flooded_graph = engine.get_graph()
    forced_flood_route = flooded_graph.find_safe_route(
        "JCT-CHD", "CAMP-MUSI", weather_severity=9, allow_flooded_fallback=True
    )
    assert forced_flood_route is not None
    assert forced_flood_route.uses_flooded_segments is True
    assert forced_flood_route.route_risk_score > dry_route.route_risk_score

    # Under FLASH_FLOOD, routes across camps produce >= 3 distinct risk values and >7 triggers approval
    engine.reset()
    engine.trigger_disruption(DisruptionType.FLASH_FLOOD)
    graph = engine.get_graph()
    camp_risks: list[float] = []
    for depot_id, camp_id in [
        ("DEP-HYD-N", "CAMP-PAT"),
        ("DEP-BHG", "CAMP-GHT"),
        ("DEP-SHM", "CAMP-IBR"),
        ("DEP-SHM", "CAMP-MUSI"),
        ("DEP-BHG", "CAMP-NAG"),
    ]:
        route = graph.find_safe_route(depot_id, camp_id, weather_severity=engine.weather.severity_score)
        assert route is not None
        assert 1.0 <= route.route_risk_score <= 10.0
        camp_risks.append(route.route_risk_score)

    assert len(set(camp_risks)) >= 3
    assert any(r > 7.0 for r in camp_risks)


def test_approval_stock_reserve_commit_release_and_safe_copies() -> None:
    """Pending-approval dispatches reserve stock; approve commits; reject releases and frees vehicle."""
    app = create_app()
    client = TestClient(app)

    # Verify public getters return defensive copies
    engine = app.state.engine
    depot_copy = engine.get_depot("DEP-SHM")
    assert depot_copy is not None
    orig_water = depot_copy.inventory.water_liters
    depot_copy.inventory.water_liters = 0
    assert engine.get_depot("DEP-SHM").inventory.water_liters == orig_water

    # Trigger FLASH_FLOOD to generate at least one REQUIRES_HUMAN_APPROVAL dispatch
    flood_res = client.post(
        "/api/simulate/disruption",
        json={"disruption_type": "FLASH_FLOOD", "force_fallback": True},
    )
    assert flood_res.status_code == 200
    snap = flood_res.json()["snapshot"]
    pending = [
        d for d in snap["dispatches"]
        if d["approval_status"] == DispatchApprovalStatus.REQUIRES_HUMAN_APPROVAL.value
    ]
    assert len(pending) >= 1

    # Find a fresh non-committed pending dispatch (stock_committed == False)
    fresh_pending = [d for d in pending if d.get("stock_committed") is False]
    assert len(fresh_pending) >= 1
    target = fresh_pending[0]
    depot_before = next(d for d in snap["depots"] if d["id"] == target["depot_id"])
    assert depot_before["reserved"]["water_liters"] >= target["cargo"]["water_liters"]

    # Rejecting must release reserved stock, keep stock >= 0, and return vehicle to IDLE
    rej_res = client.post(f"/api/dispatches/{target['dispatch_id']}/reject")
    assert rej_res.status_code == 200
    rej_body = rej_res.json()
    assert rej_body["dispatch"]["approval_status"] == DispatchApprovalStatus.REJECTED.value
    depot_after = next(
        d for d in rej_body["snapshot"]["depots"] if d["id"] == target["depot_id"]
    )
    assert depot_after["inventory"]["water_liters"] == (
        depot_before["inventory"]["water_liters"] + target["cargo"]["water_liters"]
    )
    assert depot_after["reserved"]["water_liters"] < depot_before["reserved"]["water_liters"]
    veh_after = next(
        v for v in rej_body["snapshot"]["vehicles"] if v["id"] == target["vehicle_id"]
    )
    assert veh_after["status"] == VehicleStatus.IDLE.value
    assert veh_after["current_load_kg"] == 0.0


def test_gemini_runner_timeout_retries_malformed_json_and_schema_failures() -> None:
    """Verify timeout, 429/503 exponential retries, malformed JSON, and schema failures all fall back cleanly."""
    from unittest.mock import MagicMock, patch

    from backend.agents.gemini_runner import GeminiAgentRunner
    from backend.config import Settings

    settings = Settings(
        gemini_api_key="test-key-123",
        gemini_flash_model="gemini-2.5-flash",
        gemini_fallback_models=[],
        gemini_timeout_seconds=12.5,
    )
    runner = GeminiAgentRunner(
        settings=settings,
        retry_backoff_base_seconds=0.01,
        max_retries=2,
        rate_limit_cooldown_seconds=0.0,
    )
    assert runner._client is not None

    def make_fallback() -> SentinelOutput:
        return SentinelOutput(
            hazard_zones=[],
            weather_severity_score=3,
            blocked_edge_ids=[],
            flooded_edge_ids=[],
            advisory_summary="Safe deterministic fallback.",
        )

    mock_client = MagicMock()
    runner._client = mock_client

    # 1. Timeout error -> immediate fallback with timeout reason
    mock_client.models.generate_content.side_effect = TimeoutError("Read timed out")
    res_timeout = runner.run_structured_agent_detailed(
        model_name="gemini-2.5-flash",
        system_instruction="Test",
        user_prompt="Check",
        tools=[],
        output_schema=SentinelOutput,
        fallback_fn=make_fallback,
    )
    assert res_timeout.execution_mode == "fallback"
    assert res_timeout.fallback_reason is not None
    assert "timed out" in res_timeout.fallback_reason.lower()

    # 2. HTTP 429 -> retries twice (3 attempts total) with exponential backoff then falls back
    mock_client.models.generate_content.reset_mock()
    mock_client.models.generate_content.side_effect = RuntimeError("429 RESOURCE_EXHAUSTED")
    with patch("backend.agents.gemini_runner.time.sleep") as mock_sleep:
        res_429 = runner.run_structured_agent_detailed(
            model_name="gemini-2.5-flash",
            system_instruction="Test",
            user_prompt="Check",
            tools=[],
            output_schema=SentinelOutput,
            fallback_fn=make_fallback,
        )
    assert res_429.execution_mode == "fallback"
    assert mock_client.models.generate_content.call_count == 3
    assert mock_sleep.call_count == 2
    assert res_429.fallback_reason is not None and "429" in res_429.fallback_reason

    # 3. HTTP 503 -> retries twice (3 attempts total) then falls back
    mock_client.models.generate_content.reset_mock()
    mock_client.models.generate_content.side_effect = RuntimeError("503 UNAVAILABLE")
    with patch("backend.agents.gemini_runner.time.sleep") as mock_sleep_503:
        res_503 = runner.run_structured_agent_detailed(
            model_name="gemini-2.5-flash",
            system_instruction="Test",
            user_prompt="Check",
            tools=[],
            output_schema=SentinelOutput,
            fallback_fn=make_fallback,
        )
    assert res_503.execution_mode == "fallback"
    assert mock_client.models.generate_content.call_count == 3
    assert mock_sleep_503.call_count == 2
    assert res_503.fallback_reason is not None and "503" in res_503.fallback_reason

    # 4. Malformed JSON -> valid fallback with diagnostic reason
    bad_json_resp = MagicMock()
    bad_json_resp.parsed = None
    bad_json_resp.text = "{not-valid-json"
    mock_client.models.generate_content.side_effect = [bad_json_resp]
    res_json = runner.run_structured_agent_detailed(
        model_name="gemini-2.5-flash",
        system_instruction="Test",
        user_prompt="Check",
        tools=[],
        output_schema=SentinelOutput,
        fallback_fn=make_fallback,
    )
    assert res_json.execution_mode == "fallback"
    assert res_json.output.advisory_summary == "Safe deterministic fallback."
    assert res_json.fallback_reason is not None

    # 5. Schema validation failure -> valid fallback with diagnostic reason
    wrong_schema_resp = MagicMock()
    wrong_schema_resp.parsed = None
    wrong_schema_resp.text = '{"weather_severity_score": 999}'
    mock_client.models.generate_content.side_effect = [wrong_schema_resp]
    res_schema = runner.run_structured_agent_detailed(
        model_name="gemini-2.5-flash",
        system_instruction="Test",
        user_prompt="Check",
        tools=[],
        output_schema=SentinelOutput,
        fallback_fn=make_fallback,
    )
    assert res_schema.execution_mode == "fallback"
    assert res_schema.fallback_reason is not None
    assert "validation" in res_schema.fallback_reason.lower()


def test_orchestrator_cache_and_api_rate_limiter() -> None:
    """Verify 10s world-state cache hits on unchanged state and HTTP 429 rate limiting."""
    from backend.api.rate_limiter import SlidingWindowRateLimiter
    from backend.config import Settings

    engine = SimulationEngine()
    # Mark all camps fulfilled so the first cycle leaves world state identical
    for camp in engine.camps:
        camp.fulfilled = camp.demands.model_copy()
    orch = SwarmOrchestrator(
        engine=engine,
        settings=Settings(swarm_cache_ttl_seconds=10.0),
    )
    first = orch.run_swarm_cycle(trigger_reason="Cache check", force_fallback=True)
    second = orch.run_swarm_cycle(trigger_reason="Cache check", force_fallback=True)
    assert first.cache_hit is False
    assert second.cache_hit is True
    assert first.parallel_stage_ms >= 1

    # Verify HTTP 429 enforcement after RATE_LIMIT_PER_MINUTE requests
    app = create_app()
    app.state.rate_limiter = SlidingWindowRateLimiter(max_requests_per_minute=2)
    client = TestClient(app)
    assert client.post("/api/swarm/dispatch", json={"force_fallback": True}).status_code == 200
    assert client.post("/api/swarm/dispatch", json={"force_fallback": True}).status_code == 200
    blocked = client.post("/api/swarm/dispatch", json={"force_fallback": True})
    assert blocked.status_code == 429
    assert "rate limit" in blocked.json()["detail"].lower()


def test_autonomous_monitor_triggers_cooldown_and_endpoints() -> None:
    """Test every AutonomousMonitor trigger condition, 20s cooldown, toggle, and SSE endpoints."""
    import asyncio
    from unittest.mock import MagicMock

    from backend.config import Settings
    from backend.engine.models import CampSeverity
    from backend.engine.monitor import AutonomousMonitor, EventBroadcaster

    offline_settings = Settings(gemini_api_key="")

    async def _run_monitor_checks() -> None:
        # 1. Trigger condition: new BLOCKED edge + vehicle route hazard
        engine = SimulationEngine()
        orch = SwarmOrchestrator(engine=engine, settings=offline_settings)
        spy_orch = MagicMock(wraps=orch)
        broadcaster = EventBroadcaster()
        monitor = AutonomousMonitor(
            engine=engine,
            orchestrator=spy_orch,
            broadcaster=broadcaster,
            enabled=True,
            interval_seconds=10.0,
            cooldown_seconds=20.0,
        )

        # Clean baseline tick -> 0 triggers
        res_clean = await monitor.run_tick()
        assert res_clean is None
        assert spy_orch.run_swarm_cycle_async.call_count == 0

        # Mutate: BRIDGE_COLLAPSE directly in engine
        engine.trigger_disruption(DisruptionType.BRIDGE_COLLAPSE)
        res_bridge = await monitor.run_tick()
        assert res_bridge is not None
        assert spy_orch.run_swarm_cycle_async.call_count == 1
        assert "Auto-Monitor:" in res_bridge.trigger_reason
        assert "hazard" in res_bridge.trigger_reason.lower()

        # Immediate second trigger within 20s cooldown must NOT repeat
        engine.weather.severity_score = 9
        res_cooldown = await monitor.run_tick()
        assert res_cooldown is None
        assert spy_orch.run_swarm_cycle_async.call_count == 1

        # 2. Weather severity shift >= 2
        engine.reset()
        monitor.capture_baseline(reset_cooldown=True)
        engine.weather.severity_score = 8
        res_weather = await monitor.run_tick()
        assert res_weather is not None
        assert "weather severity" in res_weather.trigger_reason.lower()

        # 3. Low depot stock crossing threshold
        engine.reset()
        monitor.capture_baseline(reset_cooldown=True)
        engine.depots[0].inventory.trauma_kits = 10
        res_low = await monitor.run_tick()
        assert res_low is not None
        assert "low depot stock" in res_low.trigger_reason.lower()

        # 4. Camp demand increase / severity change
        engine.reset()
        monitor.capture_baseline(reset_cooldown=True)
        engine.camps[4].severity = CampSeverity.CRITICAL
        res_camp = await monitor.run_tick()
        assert res_camp is not None
        assert "camp" in res_camp.trigger_reason.lower()

        # 5. Unmet shortfalls with newly available stock
        engine.reset()
        for d in engine.depots:
            d.inventory.water_liters = 2000
        monitor.capture_baseline(reset_cooldown=True)
        engine.depots[2].inventory.water_liters += 5000
        res_replenish = await monitor.run_tick()
        assert res_replenish is not None
        assert "stock" in res_replenish.trigger_reason.lower()

    asyncio.run(_run_monitor_checks())

    # 6. Monitor API endpoints (/api/monitor/status, /api/monitor/toggle, /api/events/stream)
    app = create_app(
        settings_override=Settings(
            gemini_api_key="", auto_monitor_enabled=True, weather_source="simulated"
        )
    )
    with TestClient(app) as client:
        status_res = client.get("/api/monitor/status")
        assert status_res.status_code == 200
        assert status_res.json()["enabled"] is True

        toggle_off = client.post("/api/monitor/toggle", json={"enabled": False})
        assert toggle_off.status_code == 200
        assert toggle_off.json()["enabled"] is False

        toggle_on = client.post("/api/monitor/toggle", json={"enabled": True})
        assert toggle_on.status_code == 200
        assert toggle_on.json()["enabled"] is True

        # Verify SSE stream yields an initial snapshot event frame cleanly
        with client.stream("GET", "/api/events/stream?once=true") as stream_res:
            assert stream_res.status_code == 200
            assert "text/event-stream" in stream_res.headers["content-type"]
            lines = list(stream_res.iter_lines())
            assert any("event: snapshot" in item for item in lines)
            assert any("data:" in item for item in lines)


def test_weather_provider_live_cache_fallback_and_disruption_override() -> None:
    """Verify OpenMeteoProvider success, 5-min caching, timeout/malformed fallback, and disruption override."""
    from unittest.mock import MagicMock, patch

    import httpx

    from backend.config import Settings
    from backend.engine.weather_provider import OpenMeteoProvider, WeatherManager

    # 1. Mocked live Open-Meteo success + 5-min cache reuse
    mock_resp = MagicMock()
    mock_resp.raise_for_status.return_value = None
    mock_resp.json.return_value = {
        "current": {"precipitation": 36.0, "wind_speed_10m": 35.0, "weather_code": 95}
    }
    mock_client_instance = MagicMock()
    mock_client_instance.get.return_value = mock_resp
    mock_client_cm = MagicMock()
    mock_client_cm.__enter__.return_value = mock_client_instance
    mock_client_cm.__exit__.return_value = False

    with patch("backend.engine.weather_provider.httpx.Client", return_value=mock_client_cm):
        manager = WeatherManager(
            source_mode="auto",
            cache_ttl_seconds=300.0,
            live_provider=OpenMeteoProvider(timeout_seconds=5.0),
        )
        first = manager.get_weather()
        second = manager.get_weather()
        assert first.source == "LIVE"
        assert second.source == "LIVE"
        # 1 + 36/12 (3.0) + 35/35 (1.0) + 2.0 (WMO 95) = 7
        assert first.severity_score == 7
        assert first.flood_warning is True
        assert mock_client_instance.get.call_count == 1  # Served from 5-min cache on 2nd call

    # 2. Timeout falls back cleanly to SIMULATED
    timeout_cm = MagicMock()
    timeout_cm.__enter__.return_value.get.side_effect = httpx.TimeoutException("Timed out")
    timeout_cm.__exit__.return_value = False
    with patch("backend.engine.weather_provider.httpx.Client", return_value=timeout_cm):
        mgr_timeout = WeatherManager(source_mode="auto", cache_ttl_seconds=300.0)
        w_timeout = mgr_timeout.get_weather()
        assert w_timeout.source == "SIMULATED"
        assert mgr_timeout.active_source == "SIMULATED"

    # 3. Malformed payload falls back cleanly to SIMULATED
    bad_resp = MagicMock()
    bad_resp.raise_for_status.return_value = None
    bad_resp.json.return_value = {"unexpected": "shape"}
    bad_cm = MagicMock()
    bad_cm.__enter__.return_value.get.return_value = bad_resp
    bad_cm.__exit__.return_value = False
    with patch("backend.engine.weather_provider.httpx.Client", return_value=bad_cm):
        mgr_bad = WeatherManager(source_mode="auto", cache_ttl_seconds=300.0)
        w_bad = mgr_bad.get_weather()
        assert w_bad.source == "SIMULATED"

    # 4. Simulated FLASH_FLOOD overrides live weather while disruption is active
    engine = SimulationEngine()
    engine.trigger_disruption(DisruptionType.FLASH_FLOOD)
    live_mgr = WeatherManager(source_mode="auto")
    live_mgr.get_weather = MagicMock(  # type: ignore[method-assign]
        return_value=first
    )
    updated = live_mgr.refresh_engine_weather(engine)
    assert updated is False
    assert engine.weather.severity_score == 9
    assert engine.weather.source == "SIMULATED"

    # 5. /api/health reports weather_source
    app = create_app(
        settings_override=Settings(
            gemini_api_key="", auto_monitor_enabled=False, weather_source="simulated"
        )
    )
    client = TestClient(app)
    health_res = client.get("/api/health")
    assert health_res.status_code == 200
    assert health_res.json()["weather_source"] == "SIMULATED"


def test_suppliers_procurement_and_autonomous_replenishment_cycle() -> None:
    """Surge scenario produces procurement orders, keeps supplier/depot stock >=0, and reduces unmet demand after receipt."""
    import asyncio

    from backend.config import Settings
    from backend.engine.models import ProcurementStatus
    from backend.engine.monitor import AutonomousMonitor, EventBroadcaster

    app = create_app(
        settings_override=Settings(
            gemini_api_key="",
            auto_monitor_enabled=True,
            weather_source="simulated",
            rate_limit_per_minute=20,
        )
    )
    client = TestClient(app)

    # 1. Verify /api/suppliers returns 4 regional Telangana suppliers
    sup_res = client.get("/api/suppliers")
    assert sup_res.status_code == 200
    suppliers = sup_res.json()
    assert len(suppliers) >= 4

    # 2. Trigger CAMP_SURGE_AND_STOCKOUT -> exhausts depots and produces procurement orders
    surge_res = client.post(
        "/api/simulate/disruption",
        json={"disruption_type": "CAMP_SURGE_AND_STOCKOUT", "force_fallback": True},
    )
    assert surge_res.status_code == 200
    proc_res = client.get("/api/procurement")
    assert proc_res.status_code == 200
    proc_orders = proc_res.json()
    assert len(proc_orders) >= 1
    assert any(
        p["status"] in (ProcurementStatus.PLACED.value, ProcurementStatus.IN_TRANSIT.value)
        for p in proc_orders
    )

    # Verify non-negative supplier & depot stock
    snap_after_surge = surge_res.json()["snapshot"]
    for s in snap_after_surge["suppliers"]:
        assert all(qty >= 0 for qty in s["catalogue"].values())
    for d in snap_after_surge["depots"]:
        assert all(qty >= 0 for qty in d["inventory"].values())

    # Record total unmet camp trauma_kits demand right after surge dispatch
    def _total_unmet(snapshot_dict: dict) -> int:
        total = 0
        for c in snapshot_dict["camps"]:
            for k, req in c["demands"].items():
                total += max(0, req - c["fulfilled"][k])
        return total

    unmet_before_receipt = _total_unmet(snap_after_surge)
    assert unmet_before_receipt > 0

    # 3. Advance simulation ticks so trucks deliver & procurement orders are RECEIVED
    engine: SimulationEngine = app.state.engine
    orch: SwarmOrchestrator = app.state.orchestrator
    monitor = AutonomousMonitor(
        engine=engine,
        orchestrator=orch,
        broadcaster=EventBroadcaster(),
        enabled=True,
        interval_seconds=10.0,
        cooldown_seconds=0.0,
    )
    monitor.capture_baseline(reset_cooldown=True)

    # Complete active truck deliveries and receive procurement stock
    for _ in range(4):
        engine.advance_fleet_tick(step_pct=35.0)
    received = [
        p for p in engine.get_snapshot().procurement_orders if p.status == ProcurementStatus.RECEIVED
    ]
    assert len(received) >= 1

    # 4. Next monitor tick detects replenished stock + unmet demand and auto-dispatches it
    asyncio.run(monitor.run_tick())
    unmet_after_receipt = _total_unmet(engine.get_snapshot().model_dump())
    assert unmet_after_receipt < unmet_before_receipt


def test_negotiation_loop_corrects_payload_overload_within_two_rounds() -> None:
    """Crafted state overloading a 3200 kg truck must trigger Coordinator->Inventory negotiation and converge <= 2 rounds."""
    from backend.config import Settings

    engine = SimulationEngine()
    # Keep only TRK-05 (3200 kg max payload) IDLE at DEP-SEC, and leave all other trucks EN_ROUTE elsewhere
    for v in engine.vehicles:
        if v.id == "TRK-05":
            v.status = VehicleStatus.IDLE
            v.assigned_camp_id = None
            v.cargo = SupplyBundle()
            v.current_load_kg = 0.0
            v.current_node_id = "DEP-SEC"
        else:
            v.status = VehicleStatus.EN_ROUTE
            v.assigned_camp_id = "CAMP-PAT"

    # Give CAMP-MUSI a 5200+ kg demand so Inventory initially allocates ~5600 kg (> 3200 kg TRK-05 cap)
    for c in engine.camps:
        if c.id == "CAMP-MUSI":
            c.demands = SupplyBundle(
                water_liters=4500,
                trauma_kits=200,
                food_rations=1500,
                portable_generators=10,
            )
            c.fulfilled = SupplyBundle()
        else:
            c.fulfilled = c.demands.model_copy()

    orch = SwarmOrchestrator(
        engine=engine, settings=Settings(gemini_api_key="", swarm_cache_ttl_seconds=0.0)
    )
    res = orch.run_swarm_cycle(
        trigger_reason="Negotiation Payload Overload Test",
        force_fallback=True,
        use_cache=False,
    )

    assert len(res.negotiation_log) >= 1
    assert any(
        ev.from_agent == "Coordinator"
        and ev.to_agent == "Inventory"
        and ev.round_number <= 2
        for ev in res.negotiation_log
    )

    coord_trace = res.agent_traces[-1]
    assert any("[Round 1]" in c for c in coord_trace.structured_output["conflicts_resolved"])

    trk5_orders = [d for d in res.dispatches if d.vehicle_id == "TRK-05"]
    assert len(trk5_orders) == 1
    assert trk5_orders[0].cargo_weight_kg <= 3200.0
    assert trk5_orders[0].cargo_weight_kg > 0.0


def test_tool_suite_orchestrator_sanitizers_and_api_edge_cases() -> None:
    """Exercise SwarmToolSuite methods, LLM sanitization guards, KPI checks, and API 404/injection paths."""
    from unittest.mock import MagicMock

    from backend.agents.schemas import CoordinatorDispatchDecision
    from backend.agents.tools import SwarmToolSuite
    from backend.config import Settings
    from backend.engine.weather_provider import OpenMeteoProvider, map_open_meteo_to_severity

    engine = SimulationEngine()
    suite = SwarmToolSuite(engine)
    log: list[str] = []

    for fn in suite.build_sentinel_tools(log):
        assert fn()
    for fn in suite.build_inventory_tools(log):
        assert fn()
    for fn in suite.build_fleet_tools(log):
        assert fn()
    route_tools = suite.build_routing_tools(log)
    assert route_tools[0]("DEP-SEC", "CAMP-MUSI")["primary_route"] is not None
    assert len(route_tools[1]()) >= 10
    coord_tools = suite.build_coordinator_tools(log)
    assert "depots" in coord_tools[0]()
    assert coord_tools[1]("DEP-SEC", "TRK-03", "CAMP-MUSI", 100, 5, 50, 1)["valid"] is True
    assert coord_tools[1]("BAD", "TRK-03", "CAMP-MUSI", 10, 0, 0, 0)["valid"] is False
    assert len(log) >= 9

    # Weather severity formula across WMO bands and invalid negative guard
    assert map_open_meteo_to_severity(5.0, 10.0, 53) >= 1
    assert map_open_meteo_to_severity(24.0, 20.0, 65) >= 4
    assert OpenMeteoProvider().timeout_seconds == 5.0

    # Sanitizer guards for over-allocated LLM Inventory and invalid LLM Coordinator IDs
    orch = SwarmOrchestrator(engine=engine, settings=Settings(gemini_api_key=""))
    fake_inv = InventoryOutput(
        allocations=[
            {
                "camp_id": "CAMP-MUSI",
                "camp_name": "Musi",
                "depot_id": "DEP-SEC",
                "depot_name": "Secunderabad",
                "water_liters": 999_999,
                "trauma_kits": 10,
                "food_rations": 100,
                "portable_generators": 1,
                "estimated_weight_kg": 1000.0,
            }
        ],
        shortfalls=[],
        procurement_orders=[
            {
                "supplier_id": "SUP-MED",
                "supplier_name": "Medchal",
                "destination_id": "DEP-SEC",
                "destination_name": "Secunderabad",
                "destination_type": "DEPOT",
                "water_liters": 500,
                "trauma_kits": 20,
                "food_rations": 0,
                "portable_generators": 0,
                "eta_minutes": 18.0,
                "rationale": "Test procurement",
            }
        ],
        rationale="Sanitizer test",
    )
    sanitized = orch._sanitize_inventory_output(fake_inv)
    sec_stock = engine.get_depot("DEP-SEC").inventory.water_liters
    assert sanitized.allocations[0].water_liters <= sec_stock
    assert len(sanitized.procurement_orders) == 1

    # Pure disruption injection (trigger_swarm=False), KPI check, and 404 guards
    app = create_app(
        settings_override=Settings(
            gemini_api_key="", auto_monitor_enabled=False, weather_source="simulated"
        )
    )
    client = TestClient(app)
    inj = client.post(
        "/api/simulate/disruption",
        json={"disruption_type": "FLASH_FLOOD", "trigger_swarm": False},
    )
    assert inj.status_code == 200
    assert inj.json()["agent_traces"] == []
    assert inj.json()["snapshot"]["weather"]["severity_score"] == 9

    assert client.post("/api/dispatches/NONEXISTENT/approve").status_code == 404
    assert client.post("/api/dispatches/NONEXISTENT/override").status_code == 404
    assert client.post("/api/dispatches/NONEXISTENT/reject").status_code == 404

    # Validate Coordinator validation catches blocked route & unknown vehicle
    engine.trigger_disruption(DisruptionType.BRIDGE_COLLAPSE)
    bad_coord = CoordinatorOutput(
        dispatches=[
            CoordinatorDispatchDecision(
                vehicle_id="TRK-999",
                depot_id="DEP-SEC",
                camp_id="CAMP-MUSI",
                water_liters=100,
                route_risk_score=4.0,
                requires_human_approval=False,
                approval_status="APPROVED",
                rationale="Unknown vehicle check",
            )
        ],
        decision_rationale="Check",
        swarm_latency_ms=10,
    )
    reqs = orch._validate_coordinator_draft(
        bad_coord,
        RoutingOutput(
            primary_route={
                "node_ids": ["DEP-SEC"],
                "edge_ids": [],
                "coordinates": [[17.4, 78.5]],
                "distance_km": 0.0,
                "eta_minutes": 0.0,
                "route_risk_score": 1.0,
            },
            rationale="Empty",
        ),
        round_number=1,
    )
    assert any(r.failure_type == "VEHICLE_UNAVAILABLE" for r in reqs)
    # Unused MagicMock import check clean
    assert MagicMock is not None


def test_security_headers_request_id_and_cors_resolution() -> None:
    """Verify security headers, X-Request-ID echo/sanitization, CORS credential safety, and log scrubbing."""
    from backend.api.middleware import resolve_cors_config, sanitize_log_text
    from backend.config import Settings

    origins, creds = resolve_cors_config(["*"])
    assert origins == ["*"]
    assert creds is False

    origins2, creds2 = resolve_cors_config(["http://localhost:5173"])
    assert origins2 == ["http://localhost:5173"]
    assert creds2 is True

    fake_aq = "AQ." + "TestSecretTokenValue1234567890"
    fake_aiza = "AIza" + "SyDummyTestKey12345678901234567890"
    scrubbed = sanitize_log_text(f"GEMINI_API_KEY={fake_aq} {fake_aiza}")
    assert fake_aq not in scrubbed
    assert fake_aiza not in scrubbed
    assert "[REDACTED]" in scrubbed

    app = create_app(
        settings_override=Settings(
            gemini_api_key="", auto_monitor_enabled=False, weather_source="simulated"
        )
    )
    client = TestClient(app)

    res = client.get("/api/health", headers={"X-Request-ID": "trace-abc-99"})
    assert res.status_code == 200
    assert res.headers["x-request-id"] == "trace-abc-99"
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["x-frame-options"] == "DENY"
    assert res.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert "frame-ancestors 'none'" in res.headers["content-security-policy"]

    res_bad_id = client.get("/api/health", headers={"X-Request-ID": "bad id !@#"})
    assert res_bad_id.status_code == 200
    assert res_bad_id.headers["x-request-id"] != "bad id !@#"


def test_request_validation_and_global_exception_handler() -> None:
    """Ensure Pydantic bounds return 422 and unhandled errors return clean JSON without stack traces."""
    from unittest.mock import patch

    from backend.config import Settings

    app = create_app(
        settings_override=Settings(
            gemini_api_key="", auto_monitor_enabled=False, weather_source="simulated"
        )
    )
    client = TestClient(app, raise_server_exceptions=False)

    assert client.post("/api/swarm/dispatch", json={"trigger_reason": "   "}).status_code == 422
    assert client.post("/api/swarm/dispatch", json={"unknown_field": True}).status_code == 422
    assert client.post("/api/simulate/tick", json={"step_pct": 120}).status_code == 422
    assert client.post("/api/dispatches/bad!id/approve").status_code == 422

    with patch.object(
        app.state.engine,
        "get_snapshot",
        side_effect=RuntimeError("sensitive internal stack detail should never leak"),
    ):
        boom = client.get("/api/state")
    assert boom.status_code == 500
    body = boom.json()
    assert body["detail"] == "Internal server error"
    assert body["error_code"] == "INTERNAL_ERROR"
    assert body["request_id"]
    assert "sensitive internal stack detail" not in boom.text
    assert "Traceback" not in boom.text


def test_admin_api_key_guard_health_readiness_and_metrics() -> None:
    """Verify optional ADMIN_API_KEY guard, /api/health readiness block, and /api/metrics counters."""
    from backend.config import Settings

    # 1. With ADMIN_API_KEY unset, mutating routes remain open for local demos
    open_app = create_app(
        settings_override=Settings(
            gemini_api_key="",
            auto_monitor_enabled=False,
            weather_source="simulated",
            admin_api_key="",
        )
    )
    open_client = TestClient(open_app)
    assert open_client.post("/api/simulate/reset").status_code == 200

    # 2. With ADMIN_API_KEY set, mutating admin routes enforce auth while read/metrics work
    guarded_app = create_app(
        settings_override=Settings(
            gemini_api_key="",
            auto_monitor_enabled=False,
            weather_source="simulated",
            admin_api_key="super-secret-admin-key",
        )
    )
    client = TestClient(guarded_app)

    health = client.get("/api/health")
    assert health.status_code == 200
    hjson = health.json()
    assert hjson["suppliers_count"] == 4
    assert hjson["readiness"] == {
        "weather_source": "SIMULATED",
        "gemini_configured": False,
        "monitor_running": False,
        "suppliers_count": 4,
    }

    # Missing or wrong key -> 401 on all 6 guarded mutating routes
    for method_path, payload in [
        ("/api/simulate/disruption", {"disruption_type": "FLASH_FLOOD"}),
        ("/api/simulate/reset", None),
        ("/api/monitor/toggle", {"enabled": False}),
        ("/api/dispatches/DSP-MISSING/approve", None),
        ("/api/dispatches/DSP-MISSING/override", None),
        ("/api/dispatches/DSP-MISSING/reject", None),
    ]:
        r_missing = client.post(method_path, json=payload) if payload else client.post(method_path)
        assert r_missing.status_code == 401
        r_wrong = (
            client.post(method_path, json=payload, headers={"X-Admin-Key": "wrong"})
            if payload
            else client.post(method_path, headers={"X-Admin-Key": "wrong"})
        )
        assert r_wrong.status_code == 401

    # Valid X-Admin-Key or Bearer token succeeds & updates /api/metrics
    ok_res = client.post(
        "/api/simulate/disruption",
        json={"disruption_type": "FLASH_FLOOD"},
        headers={"X-Admin-Key": "super-secret-admin-key"},
    )
    assert ok_res.status_code == 200
    assert (
        client.post(
            "/api/monitor/toggle",
            json={"enabled": True},
            headers={"Authorization": "Bearer super-secret-admin-key"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/dispatches/DSP-MISSING/approve",
            headers={"X-Admin-Key": "super-secret-admin-key"},
        ).status_code
        == 404
    )

    metrics = client.get("/api/metrics")
    assert metrics.status_code == 200
    mjson = metrics.json()
    assert mjson["swarm_cycles"] == 1
    assert mjson["fallbacks"] == 1
    assert mjson["avg_latency_ms"] >= 1.0


def test_spa_static_serving_and_api_404_isolation(tmp_path) -> None:
    """Verify FastAPI serves built frontend SPA index/assets without shadowing unknown /api routes."""
    from backend.config import Settings

    dist_dir = tmp_path / "dist"
    assets_dir = dist_dir / "assets"
    assets_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text("<html><body>AegisSwarm SPA</body></html>", encoding="utf-8")
    (assets_dir / "app.js").write_text("console.log('aegis');", encoding="utf-8")

    app = create_app(
        settings_override=Settings(
            gemini_api_key="", auto_monitor_enabled=False, weather_source="simulated"
        ),
        frontend_dist_dir=dist_dir,
    )
    client = TestClient(app)

    root_res = client.get("/")
    assert root_res.status_code == 200
    assert "AegisSwarm SPA" in root_res.text

    spa_res = client.get("/dashboard/dispatches")
    assert spa_res.status_code == 200
    assert "AegisSwarm SPA" in spa_res.text

    asset_res = client.get("/assets/app.js")
    assert asset_res.status_code == 200
    assert "console.log('aegis')" in asset_res.text

    api_404 = client.get("/api/does-not-exist")
    assert api_404.status_code == 404
    assert api_404.json()["detail"] == "API endpoint not found."


def test_rate_limiter_bounded_memory_and_orchestrator_cache_eviction() -> None:
    """Verify rate limiter key eviction and orchestrator cache TTL/capacity pruning."""
    import time

    from backend.api.rate_limiter import SlidingWindowRateLimiter
    from backend.config import Settings

    limiter = SlidingWindowRateLimiter(
        max_requests_per_minute=2, window_seconds=0.02, max_tracked_keys=16
    )
    for idx in range(40):
        allowed, _ = limiter.allow(f"10.0.0.{idx}")
        assert allowed is True
    assert len(limiter._hits) <= 16

    time.sleep(0.03)
    assert limiter.allow("10.0.1.99") == (True, 0)
    limiter.reset()
    assert len(limiter._hits) == 0

    engine = SimulationEngine()
    orch = SwarmOrchestrator(
        engine=engine,
        settings=Settings(gemini_api_key="", swarm_cache_ttl_seconds=60.0),
    )
    sample = orch.run_swarm_cycle(force_fallback=True, use_cache=False)
    for idx in range(75):
        orch._store_cached_cycle(f"hash-{idx}", sample)
    assert len(orch._response_cache) <= 64


def test_gemini_model_standardization_cooldown_and_asyncio_gather() -> None:
    """Verify Gemini 2.5 defaults, 429 fast quota cooldown, and asyncio.gather Stage-1 execution."""
    import asyncio
    from unittest.mock import MagicMock

    from backend.agents.gemini_runner import GeminiAgentRunner
    from backend.config import Settings, normalize_gemini_model

    assert normalize_gemini_model("gemini-3.5-flash", "gemini-2.5-flash") == "gemini-2.5-flash"
    assert normalize_gemini_model("gemini-4-hydrogen", "gemini-2.5-pro") == "gemini-2.5-pro"
    assert normalize_gemini_model("gemini-2.5-flash-lite", "gemini-2.5-flash") == "gemini-2.5-flash-lite"

    settings = Settings(gemini_api_key="test-key-123")
    assert settings.gemini_flash_model == "gemini-2.5-flash"
    assert settings.gemini_pro_model == "gemini-2.5-pro"

    runner = GeminiAgentRunner(settings=settings, retry_backoff_base_seconds=0.0)
    assert runner.max_retries == 1
    mock_client = MagicMock()
    mock_client.models.generate_content.side_effect = RuntimeError("429 RESOURCE_EXHAUSTED")
    runner._client = mock_client

    def make_fallback() -> SentinelOutput:
        return SentinelOutput(
            hazard_zones=[],
            weather_severity_score=3,
            blocked_edge_ids=[],
            flooded_edge_ids=[],
            advisory_summary="Fast cooldown fallback.",
        )

    # First 429 exhausts 1 retry (2 calls total) and arms cooldown
    first = runner.run_structured_agent_detailed(
        model_name="gemini-2.5-flash",
        system_instruction="Test",
        user_prompt="Check",
        tools=[],
        output_schema=SentinelOutput,
        fallback_fn=make_fallback,
    )
    assert first.execution_mode == "fallback"
    assert mock_client.models.generate_content.call_count == 2

    # Second call during cooldown fast-fails immediately with 0 extra network calls
    mock_client.models.generate_content.reset_mock()
    second = runner.run_structured_agent_detailed(
        model_name="gemini-2.5-pro",
        system_instruction="Test",
        user_prompt="Synthesize",
        tools=[],
        output_schema=SentinelOutput,
        fallback_fn=make_fallback,
    )
    assert second.execution_mode == "fallback"
    assert second.fallback_reason is not None and "cooldown" in second.fallback_reason.lower()
    assert mock_client.models.generate_content.call_count == 0

    # Verify asyncio.gather orchestrator pipeline
    engine = SimulationEngine()
    orch = SwarmOrchestrator(
        engine=engine,
        settings=Settings(gemini_api_key="", auto_monitor_enabled=False),
    )
    async_res = asyncio.run(
        orch.run_swarm_cycle_async(trigger_reason="Async Gather Test", force_fallback=True, use_cache=False)
    )
    assert len(async_res.agent_traces) == 5
    assert async_res.dispatches
    blocked = {e.id for e in async_res.snapshot.edges if e.status == RoadStatus.BLOCKED}
    for d in async_res.dispatches:
        assert not (set(d.primary_route.edge_ids) & blocked)


def test_kpi_utilization_accuracy_and_dispatch_sync_lifecycle() -> None:
    """Verify Fleet Utilization reflects active/en-route vehicles only (0% when delivered) and syncs with /api/swarm/dispatch."""
    from backend.config import Settings

    engine = SimulationEngine()
    baseline_kpis = engine.compute_kpis()
    assert baseline_kpis.active_relief_orders == 2
    assert baseline_kpis.fleet_utilization_pct == 33.3
    assert baseline_kpis.swarm_decision_latency_ms == 0

    # Deliver active baseline missions completely -> utilization drops cleanly to 0%
    for _ in range(6):
        engine.advance_fleet_tick(step_pct=25.0)
    delivered_kpis = engine.compute_kpis()
    assert delivered_kpis.active_relief_orders == 0
    assert delivered_kpis.avg_delivery_eta_min == 0.0
    assert delivered_kpis.fleet_utilization_pct == 0.0

    # Run dispatch API -> active relief orders, ETA, utilization, and latency all update cleanly
    app = create_app(
        settings_override=Settings(
            gemini_api_key="", auto_monitor_enabled=False, weather_source="simulated"
        )
    )
    client = TestClient(app)
    res = client.post("/api/swarm/dispatch", json={"trigger_reason": "KPI Sync Test"})
    assert res.status_code == 200
    body = res.json()
    kpis = body["snapshot"]["kpis"]
    assert kpis["active_relief_orders"] == len(body["snapshot"]["dispatches"])
    assert kpis["active_relief_orders"] >= 2
    assert kpis["avg_delivery_eta_min"] > 0.0
    assert 0.0 < kpis["fleet_utilization_pct"] <= 100.0
    assert kpis["swarm_decision_latency_ms"] >= 1
    for depot in body["snapshot"]["depots"]:
        assert all(v >= 0 for v in depot["inventory"].values())


def test_reset_restores_clean_state_after_every_disruption() -> None:
    """Resetting after any disruption cleanly restores roads, depot/supplier stock, and baseline KPIs."""
    from backend.config import Settings

    app = create_app(
        settings_override=Settings(
            gemini_api_key="",
            auto_monitor_enabled=False,
            weather_source="simulated",
            rate_limit_per_minute=30,
        )
    )
    client = TestClient(app)
    baseline = client.get("/api/state").json()["snapshot"]
    baseline_depot_stock = {d["id"]: d["inventory"] for d in baseline["depots"]}
    baseline_sup_stock = {s["id"]: s["catalogue"] for s in baseline["suppliers"]}

    for disruption in ("FLASH_FLOOD", "BRIDGE_COLLAPSE", "CAMP_SURGE_AND_STOCKOUT"):
        disrupt_res = client.post(
            "/api/simulate/disruption",
            json={"disruption_type": disruption},
        )
        assert disrupt_res.status_code == 200
        assert disrupt_res.json()["snapshot"]["active_disruption"] == disruption

        reset_res = client.post("/api/simulate/reset")
        assert reset_res.status_code == 200
        reset_snap = reset_res.json()["snapshot"]
        assert reset_snap["active_disruption"] is None
        assert reset_snap["kpis"]["swarm_decision_latency_ms"] == 0
        assert all(edge["status"] == "OPEN" for edge in reset_snap["edges"])
        for depot in reset_snap["depots"]:
            assert depot["inventory"] == baseline_depot_stock[depot["id"]]
        for supplier in reset_snap["suppliers"]:
            assert supplier["catalogue"] == baseline_sup_stock[supplier["id"]]


def test_zero_stock_and_tight_payload_constraints_never_crash_or_go_negative() -> None:
    """Empty depot inventories and low truck payload caps yield valid non-negative fallback outputs."""
    from backend.config import Settings

    engine = SimulationEngine()
    with engine._lock:
        for depot in engine.depots:
            depot.inventory = SupplyBundle(
                water_liters=0, trauma_kits=0, food_rations=0, portable_generators=0
            )
        for vehicle in engine.vehicles:
            vehicle.max_payload_kg = 50.0

    orch = SwarmOrchestrator(
        engine=engine,
        settings=Settings(gemini_api_key="", auto_monitor_enabled=False),
    )
    inv_out = solve_inventory_fallback(engine)
    assert inv_out.allocations == []
    assert len(inv_out.shortfalls) > 0
    assert len(inv_out.procurement_orders) > 0

    cycle = orch.run_swarm_cycle(
        trigger_reason="Zero-Stock Tight-Payload Edge Test",
        force_fallback=True,
        use_cache=False,
    )
    assert len(cycle.agent_traces) == 5
    for depot in cycle.snapshot.depots:
        assert all(val >= 0 for val in depot.inventory.as_dict().values())
        assert all(val >= 0 for val in depot.reserved.as_dict().values())
    for supplier in cycle.snapshot.suppliers:
        assert all(val >= 0 for val in supplier.catalogue.as_dict().values())


def test_combined_offline_gemini_and_weather_fallback_end_to_end(monkeypatch) -> None:
    """When both Open-Meteo is unreachable and GEMINI_API_KEY is unset, full E2E pipeline succeeds."""
    import httpx

    from backend.config import Settings
    from backend.engine import weather_provider

    class OfflineHttpxClient:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_exc) -> None:
            return None

        def get(self, *_args, **_kwargs):
            raise httpx.TimeoutException("Open-Meteo unreachable in offline environment")

    monkeypatch.setattr(weather_provider.httpx, "Client", OfflineHttpxClient)

    app = create_app(
        settings_override=Settings(
            gemini_api_key="",
            weather_source="auto",
            auto_monitor_enabled=False,
            rate_limit_per_minute=20,
        )
    )
    with TestClient(app) as client:
        health = client.get("/api/health").json()
        assert health["gemini_configured"] is False
        assert health["weather_source"] == "SIMULATED"

        res = client.post(
            "/api/simulate/disruption",
            json={"disruption_type": "FLASH_FLOOD"},
        )
        assert res.status_code == 200
        payload = res.json()
        assert payload["execution_mode"] == "fallback"
        assert len(payload["agent_traces"]) == 5
        blocked_ids = {
            e["id"] for e in payload["snapshot"]["edges"] if e["status"] == RoadStatus.BLOCKED.value
        }
        for order in payload["dispatches"]:
            assert not (set(order["primary_route"]["edge_ids"]) & blocked_ids)













