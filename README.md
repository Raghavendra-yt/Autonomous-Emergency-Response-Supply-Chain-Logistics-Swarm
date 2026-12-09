# AegisSwarm — Autonomous Emergency Response & Supply Chain Logistics Swarm

Built for the **Google × Hack2skill PromptWars** challenge, **AegisSwarm** is a full-stack disaster logistics command center combining a deterministic Hyderabad / Telangana constraint engine with a 5-agent collaborative **Gemini 2.5** swarm (`gemini-2.5-flash` + `gemini-2.5-pro`) using **Function Calling** and **Structured Outputs**.

---

## Architecture Overview

```mermaid
flowchart LR
    UI["React + Vite + Leaflet Command Center"] -->|REST JSON| API["FastAPI Server (/api)"]
    API --> ENG["Deterministic Simulation Engine"]
    API --> ORCH["5-Agent Swarm Orchestrator"]

    subgraph ENGINE["Deterministic Constraint Engine (/backend/engine)"]
        ENG --> MODELS["Entities: 4 Depots, 6 Vehicles, 5 Camps"]
        ENG --> GRAPH["Weighted Road Graph + A* Safe Solver"]
        ENG --> SIM["Live Disruption Simulator"]
    end

    subgraph SWARM["5-Agent Collaborative Swarm (/backend/agents)"]
        A1["1. Weather & Hazard Sentinel (gemini-2.5-flash)"] --> A2["2. Inventory & Supplier Matcher (gemini-2.5-flash)"]
        A2 --> A3["3. Fleet & Telemetry Tracker (gemini-2.5-flash)"]
        A3 --> A4["4. Safe Route & Risk Optimizer (gemini-2.5-flash)"]
        A4 --> A5["5. Swarm Coordinator & Dispatcher (gemini-2.5-pro)"]
    end

    ORCH -->|Function Calling Tools| ENG
    ORCH -->|Pydantic response_schema| SWARM
    ORCH -->|Automatic Rate-Limit / Offline Guard| FB["Deterministic Fallback Solvers"]
    A5 -->|Risk > 7 Flag| HITL["Human-in-the-Loop Approval / Route Override"]
```

---

## Core Capabilities

- **Hyderabad / Telangana Regional Simulation Grid:**
  - **4 Regional Supply Depots:** Hyderabad North (`DEP-HYD-N`), Secunderabad (`DEP-SEC`), Shamshabad (`DEP-SHM`), and Bhongir (`DEP-BHG`) with live inventory for `water_liters`, `trauma_kits`, `food_rations`, and `portable_generators`.
  - **6 Relief Fleet Vehicles (`TRK-01` to `TRK-06`):** Real-time coordinates, `max_payload_kg`, `fuel_range_km`, `assigned_depot`, and lifecycle status (`IDLE`, `EN_ROUTE`, `REROUTING`, `DELIVERED`).
  - **5 Disaster Relief Camps:** `CRITICAL`, `HIGH`, and `MODERATE` triage priorities across Musi Riverfront, Nagole Basin, Patancheru, Ibrahimpatnam, and Ghatkesar.
  - **Weighted Road Graph & A* Safe Solver:** Strictly excludes `BLOCKED` segments and heavily penalizes `FLOODED` corridors while computing primary and distinct backup routes.
- **One-Click Live Disruption Triggers:**
  - `FLASH_FLOOD`: Inundates low-lying river basin edges and spikes weather severity to `9/10`.
  - `BRIDGE_COLLAPSE`: Blocks primary arterial bridge segments and diverts active `EN_ROUTE` convoys mid-journey.
  - `CAMP_SURGE_AND_STOCKOUT`: Depletes Secunderabad Depot `trauma_kits` to zero and spikes camp demand, forcing multi-depot split fulfillment.
- **5-Agent Structured Gemini Swarm + Deterministic Fallback:**
  - Every agent inspects live engine telemetry via Gemini Function Calling tools and emits strict Pydantic v2 `response_schema` JSON.
  - Automatically falls back to deterministic constraint solvers if `GEMINI_API_KEY` is omitted or external API rate limits occur.
  - Any dispatch with `route_risk_score > 7.0` is flagged `REQUIRES_HUMAN_APPROVAL` for operator sign-off or backup route override.

---

## Setup Instructions

### 1. Environment Configuration

```bash
cp .env.example .env
# Optional: set GEMINI_API_KEY in .env for live Gemini 2.5 Flash/Pro calls.
# Without a key, AegisSwarm seamlessly executes using its deterministic solver.
```

### 2. Backend Setup (Python 3.11+)

```bash
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# Linux / macOS:
# source .venv/bin/activate

pip install -r requirements.txt
uvicorn backend.main:app --reload --port 8000
```

### 3. Frontend Setup (Node.js 20+)

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173` in your browser.

### 4. Running Automated Tests & Production Build

```bash
# Run pytest unit & integration suite
pytest -v tests/test_swarm.py

# Build production frontend bundle
cd frontend && npm run build
```

---

## API Documentation

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/api/health` | Returns backend health status, active disruption state, and Gemini configuration status. |
| `GET` | `/api/state` | Returns the complete `WorldSnapshot` (depots, vehicles, camps, road graph, KPIs, dispatches) and latest 5-agent reasoning trace. |
| `POST` | `/api/swarm/dispatch` | Executes the 5-agent swarm pipeline (`Sentinel` → `Inventory` → `Fleet` → `Router` → `Coordinator`) and applies conflict-free dispatches. |
| `POST` | `/api/simulate/disruption` | Triggers `FLASH_FLOOD`, `BRIDGE_COLLAPSE`, or `CAMP_SURGE_AND_STOCKOUT`, mutates world state immediately, and triggers the AI swarm. |
| `POST` | `/api/simulate/reset` | Restores all depots, roads, fleet trucks, weather, and camps to the seeded baseline state. |
| `POST` | `/api/simulate/tick` | Advances `EN_ROUTE` vehicles along their active route polylines. |
| `POST` | `/api/dispatches/{dispatch_id}/approve` | Human operator approves a high-risk dispatch order (`REQUIRES_HUMAN_APPROVAL` → `APPROVED`). |
| `POST` | `/api/dispatches/{dispatch_id}/override` | Human operator overrides a dispatch to its backup safe corridor (`OVERRIDDEN`). |

### Example Request: Trigger Disruption

```bash
curl -X POST http://localhost:8000/api/simulate/disruption \
  -H "Content-Type: application/json" \
  -d '{"disruption_type": "FLASH_FLOOD"}'
```
