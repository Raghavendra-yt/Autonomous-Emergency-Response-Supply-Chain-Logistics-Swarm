# AegisSwarm — Autonomous Emergency Response & Supply Chain Logistics Swarm

Built for the **Google × Hack2skill PromptWars** challenge, **AegisSwarm** is a production-hardened, full-stack disaster logistics command center combining a deterministic Hyderabad / Telangana constraint engine, an autonomous trigger-monitoring loop, regional supplier replenishment, and a 5-agent collaborative **Gemini** swarm (`gemini-2.5-flash` + `gemini-2.5-pro`) with bounded multi-agent negotiation and automatic deterministic fallback.

## Submission Links (Placeholders)
- **Live Cloud Run URL:** `[TBD — Deploy via deploy/cloudrun.md and paste live service URL here]`
- **2-Minute Demo Video:** `[TBD — Upload walkthrough recording following docs/DEMO.md and paste link here]`

---

## Problem Statement Mapping

| Challenge Requirement | Implementing Files & Capabilities |
| :--- | :--- |
| Monitor weather & road hazards autonomously | [weather_provider.py](backend/engine/weather_provider.py) (`OpenMeteoProvider` + `SimulatedProvider`), [monitor.py](backend/engine/monitor.py) (`AutonomousMonitor`), [fallback_solvers.py](backend/agents/fallback_solvers.py) |
| Track live vehicle positions, payload & fuel constraints | [models.py](backend/engine/models.py) (`ReliefVehicle`), [seed_data.py](backend/engine/seed_data.py) (`TRK-01`..`TRK-06` with 2 baseline `EN_ROUTE`), [simulator.py](backend/engine/simulator.py) (`advance_fleet_tick`) |
| Identify depot stock & fulfill shortfalls via suppliers | [simulator.py](backend/engine/simulator.py) (reserve/commit/release ledger + `place_procurement_orders`), [seed_data.py](backend/engine/seed_data.py) (`4 Depots`, `4 Regional Suppliers`) |
| Determine safe routes avoiding flooded/blocked roads | [graph.py](backend/engine/graph.py) (A* safe-path solver strictly forbidding `BLOCKED` edges + continuous `[1.0..10.0]` risk function) |
| Collaborate across specialized AI agents with real negotiation | [orchestrator.py](backend/agents/orchestrator.py) (concurrent Stage 1 + 2-round `RevisionRequest` negotiation loop), [gemini_runner.py](backend/agents/gemini_runner.py), [schemas.py](backend/agents/schemas.py) |
| Human-in-the-loop safety & accessible command dashboard | [SwarmPanel.jsx](frontend/src/components/SwarmPanel.jsx) (`Approve / Override / Reject` for Risk `> 7.0`), [TacticalMap.jsx](frontend/src/components/TacticalMap.jsx), [TopControlBar.jsx](frontend/src/components/TopControlBar.jsx), [MapErrorBoundary.jsx](frontend/src/components/MapErrorBoundary.jsx) |
| Production hardening, testing & single-container deploy | [middleware.py](backend/api/middleware.py), [rate_limiter.py](backend/api/rate_limiter.py), [Dockerfile](Dockerfile), [cloudrun.md](deploy/cloudrun.md), [ci.yml](.github/workflows/ci.yml) |

---

## Architecture Overview

![AegisSwarm Architecture Diagram](docs/architecture.svg)

```mermaid
flowchart LR
    UI["React + Vite + Leaflet Command Center"] <-->|"REST + SSE /api/events/stream"| API["FastAPI + Security Middleware (/api)"]
    API --> MON["AutonomousMonitor (10s Trigger Diff + 20s Cooldown)"]
    API --> ENG["SimulationEngine + Reserve/Commit Ledger"]
    MON -->|"Weather Refresh + Auto-Dispatch"| ORCH["SwarmOrchestrator"]
    API --> ORCH

    subgraph ENGINE["Deterministic Constraint Engine (/backend/engine)"]
        ENG --> ENT["4 Depots, 4 Suppliers, 6 Vehicles, 5 Camps"]
        ENG --> GRAPH["Weighted Road Graph + A* Safe Solver + Risk [1..10]"]
        ENG --> WTH["Open-Meteo Live Weather / Simulated Override"]
    end

    subgraph SWARM["Concurrent + Negotiated 5-Agent Swarm (/backend/agents)"]
        S1["Stage 1 (ThreadPoolExecutor x3): Sentinel | Inventory+Procurement | Fleet"]
        S2["Stage 2: Safe Route & Risk Optimizer (A*)"]
        S3["Stage 3: Swarm Coordinator + <=2 Round Revision Loop"]
        S1 --> S2 --> S3
    end

    ORCH -->|"Function Calling + Pydantic response_schema"| SWARM
    ORCH -->|"10s SHA-256 Cache & Backoff Fallback"| FB["Deterministic Solvers"]
    S3 -->|"Risk > 7.0 Reserve Stock"| HITL["Operator Approve / Override / Reject"]
```

Further deep-dive documentation is available in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

---

## Key Workflows

### 1. Concurrent Stage 1 & Bounded Multi-Agent Negotiation
- **Concurrency & Latency Speed-Up:** `Sentinel`, `Inventory`, and `Fleet` inspect disjoint simulation read views concurrently inside `ThreadPoolExecutor(max_workers=3)` (`parallel_stage_ms`), reducing Stage 1 wall-clock wait time relative to 3 sequential network round-trips (measured at `71 ms` under simulated `3 x 60 ms` network delays vs `180 ms` sequential). Identical steady-state cycles within `SWARM_CACHE_TTL_SECONDS` (`10s` default) reuse a SHA-256 world-state cache (`cache_hit=true`).
- **2-Round Collaborative Revision Loop:** After the `Coordinator` synthesizes tentative dispatches, `SwarmOrchestrator._validate_coordinator_draft()` checks payload caps, depot availability, fuel range, and forbidden `BLOCKED` road edges. For every violation, it emits a typed `RevisionRequest` back to the owning specialist (`Inventory` for stock/payload, `Fleet` for vehicle/range, `Router` for missing/blocked routes), re-runs only affected specialists with constraint feedback (up to `2` rounds), and logs resolved disputes in `negotiation_log` and `conflicts_resolved`.

### 2. Autonomous Background Loop (`AutonomousMonitor`)
Started automatically in FastAPI `lifespan` (`AUTO_MONITOR_ENABLED=true`, `AUTO_MONITOR_INTERVAL_SECONDS=10`), each tick:
1. Refreshes weather via `WeatherManager` (`OpenMeteoProvider` or `SimulatedProvider`).
2. Advances active `EN_ROUTE` vehicles and in-transit supplier `ProcurementOrder`s on the backend (replacing client-side polling mutations).
3. Diffs current telemetry against `MonitorBaseline` across 6 trigger classes: newly `BLOCKED`/`FLOODED` edges, weather severity change `>= 2`, depot item dropping below low-stock threshold, camp demand/severity increase, active truck route intersecting a hazard, or unmet camp shortfalls when depot stock increased.
4. Enforces a `20s` cooldown between autonomous dispatches and streams `snapshot`, `swarm`, and `monitor` events via `GET /api/events/stream` SSE.

### 3. Reserve / Commit / Release & Supplier Replenishment
- Dispatches with `route_risk_score > 7.0` move depot stock into `Depot.reserved` (`stock_committed=false`, `REQUIRES_HUMAN_APPROVAL`).
  - **Approve / Override:** Commits reserved stock and sets vehicle `EN_ROUTE`.
  - **Reject:** Releases reserved stock back to available inventory, reverses camp fulfilment credit, and resets the vehicle to `IDLE`.
- When depot inventory cannot meet surge demands (`CAMP_SURGE_AND_STOCKOUT`), Inventory pairs shortfalls with regional Telangana suppliers (`SUP-MED`, `SUP-SAN`, `SUP-YAD`, `SUP-MAH`) ranked by stock coverage, safe-graph ETA, and reliability (`PLACED -> IN_TRANSIT -> RECEIVED`). Upon receipt, replenished depot stock triggers `AutonomousMonitor` to dispatch a follow-up relief truck automatically.

---

## Honest Disclosure: Simulated vs. Live

Every runtime boundary is surfaced explicitly in `/api/health` and the UI **Telemetry Provenance** header strip:

| Component | Mode | Behavior |
| :--- | :--- | :--- |
| **Regional Weather** | `LIVE` or `SIMULATED` | `WEATHER_SOURCE=auto` queries Open-Meteo (`5s` timeout, `5m` cache) for Hyderabad `17.3850, 78.4867` using WMO code, rainfall (`mm/hr`), and wind (`kph`). Falls back seamlessly to `SimulatedProvider` offline or whenever a manual disruption scenario (`FLASH_FLOOD`, etc.) is active. |
| **AI Reasoning** | `GEMINI` or `FALLBACK` | Uses `google-genai` (`GEMINI_FLASH_MODEL` / `GEMINI_PRO_MODEL`) with configured `HttpOptions` timeout, 2x exponential backoff on `429/503`, env `GEMINI_FALLBACK_MODELS`, and honest tracing (`tools_called` populated only from real Gemini function calls; offline fallback runs log `inspection_mode="deterministic_engine_read"` and `engine_reads`). |
| **Grid, Fleet & Inventory** | `SIMULATED` | Regional Hyderabad/Telangana road network, 4 depots, 4 suppliers, 6 fleet vehicles, and 5 camps run deterministically in-memory (`SimulationEngine`). |
| **Autonomous Loop & SSE** | `LIVE` or `PAUSED` | Real background `asyncio` task on FastAPI pushing live updates over HTTP `text/event-stream` (`GET /api/events/stream`). |

### Current Limitations
- Simulation state, metrics, and rate-limiter windows are stored in-process (`--max-instances=1` required on Cloud Run rather than multi-replica horizontal autoscaling without external Redis/Postgres).
- Telemetry GPS interpolation advances vehicles cleanly along computed waypoints rather than querying physical fleet IoT brokers.
- When `google-genai` encounters strict schema + tool restrictions on older preview models, `GeminiAgentRunner` automatically falls back from single-call tool+schema mode to two-phase execution or deterministic solvers.

---

## API Reference

When `ADMIN_API_KEY` is configured in `.env`, all mutating admin endpoints marked **[Admin Key]** require header `X-Admin-Key: <key>` or `Authorization: Bearer <key>`. When `ADMIN_API_KEY` is unset, all endpoints remain open for local demos.

| Method & Path | Purpose | Auth / Guard |
| :--- | :--- | :--- |
| `GET /api/health` | Health summary, model config, and `readiness` block (`weather_source`, `gemini_configured`, `monitor_running`, `suppliers_count`) | Open |
| `GET /api/metrics` | Counters for `swarm_cycles`, `autonomous_cycles`, `fallbacks`, `fallback_agent_steps`, `cache_hits`, `avg_latency_ms` | Open |
| `GET /api/state` | Full world `snapshot`, latest `last_swarm` trace, and `monitor` status | Open |
| `GET /api/suppliers` | List regional Telangana suppliers (`SUP-*`) and live catalogue quantities | Open |
| `GET /api/procurement` | List supplier replenishment orders (`PLACED`, `IN_TRANSIT`, `RECEIVED`) | Open |
| `GET /api/monitor/status` | AutonomousMonitor enabled/running status, last check timestamp, and event feed | Open |
| `POST /api/monitor/toggle` | Enable, disable, or toggle background Auto-Monitor loop | **[Admin Key]** |
| `GET /api/events/stream` | Real-time Server-Sent Events (`snapshot`, `swarm`, `monitor`; supports `?once=true`) | Open |
| `POST /api/swarm/dispatch` | Manually execute 5-agent swarm pipeline (`trigger_reason`, `force_fallback`) | Rate-limited (`429`) |
| `POST /api/simulate/disruption` | Trigger `FLASH_FLOOD`, `BRIDGE_COLLAPSE`, or `CAMP_SURGE_AND_STOCKOUT` (`trigger_swarm` optional) | Rate-limited + **[Admin Key]** |
| `POST /api/simulate/reset` | Reset world state to deterministic Hyderabad baseline | **[Admin Key]** |
| `POST /api/simulate/tick` | Manually step `EN_ROUTE` fleet & procurement progress (`step_pct` `[1..50]`) | Open |
| `POST /api/dispatches/{dispatch_id}/approve` | Approve high-risk dispatch, commit reserved stock, dispatch vehicle | **[Admin Key]** |
| `POST /api/dispatches/{dispatch_id}/override` | Switch high-risk dispatch to safe backup corridor & commit reserved stock | **[Admin Key]** |
| `POST /api/dispatches/{dispatch_id}/reject` | Reject dispatch, release reserved stock back to depot, reset truck `IDLE` | **[Admin Key]** |

---

## Local Setup, Testing & Quality Gates

### Environment Setup
```bash
cp .env.example .env
# Optional: set GEMINI_API_KEY in .env for live Gemini calls.
# Leave GEMINI_API_KEY empty to run cleanly in deterministic solver mode.
```

### Run Locally (Backend + Frontend Dev Servers)
```bash
python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
# Linux/macOS:        source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
uvicorn backend.main:app --reload --port 8000

# In a second terminal:
cd frontend
npm ci
npm run dev
```

Or serve the pre-built production bundle from a single FastAPI origin on port `8080`:
```bash
make build
uvicorn backend.main:app --host 0.0.0.0 --port 8080
```

### Run Automated Tests, Coverage & Security Checks
```bash
# Backend pytest suite + 80% coverage gate
pytest -q --cov=backend --cov-report=term-missing --cov-fail-under=80

# Static lint & secret scanner
ruff check .
python scripts/check_no_secrets.py

# Frontend Vitest suite (including axe-core accessibility check) + Vite build
cd frontend && npm test && npm run build
```

You can also invoke these via `Makefile`:
`make dev`, `make test`, `make lint`, `make build`, `make docker`.

---

## Deployment

- **Local Docker Compose (single port `8080`, non-root user, healthcheck):**
  ```bash
  docker compose up --build
  ```
- **Google Cloud Run (with Secret Manager for `GEMINI_API_KEY` & optional `ADMIN_API_KEY`):**
  Follow [deploy/cloudrun.md](deploy/cloudrun.md).

---

## 2-Minute Judge Demo Script

See full step-by-step instructions and expected outputs in [docs/DEMO.md](docs/DEMO.md):
1. **0:00 – 0:25:** Inspect the **Telemetry Provenance** strip and baseline map (`TRK-01` & `TRK-05` `EN_ROUTE`, `0 ms` initial latency, `SUP-*` Telangana suppliers).
2. **0:25 – 1:05:** Click **"Trigger Flash Flood"** -> verify flooded red edges, honest fallback/Gemini trace badges, negotiation log, and test **"Override Route"** or **"Reject Dispatch"** on high-risk (`> 7.0`) governance alerts.
3. **1:05 – 1:30:** Click **"Reset Simulation"**, then **"Simulate Bridge Blockade"** -> observe active arterial trucks diverting mid-journey with zero `BLOCKED` edges used.
4. **1:30 – 2:00:** Click **"Trigger Demand Surge"** -> observe Secunderabad trauma stockout forcing multi-depot split fulfillment plus automatic `Procurement Orders` replenishment.
