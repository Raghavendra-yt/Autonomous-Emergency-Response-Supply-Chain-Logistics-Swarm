# AegisSwarm System Architecture

![AegisSwarm Architecture Diagram](architecture.svg)

## 1. Layered Overview

AegisSwarm separates concerns across four strict layers:

1. **Command Center UI (`frontend/src/`)**: Light-themed React 19 + Tailwind CSS + Leaflet dashboard wrapped in `MapErrorBoundary`, subscribing to `/api/events/stream` Server-Sent Events (with 8s read-only polling fallback) and rendering a top-level **Telemetry Provenance** strip (`SIMULATED`, `LIVE`, `GEMINI`, `FALLBACK`).
2. **Hardened FastAPI & Autonomy Layer (`backend/main.py`, `backend/api/`, `backend/engine/monitor.py`)**:
   - Pure ASGI `SecurityHeadersAndRequestIDMiddleware` injects `X-Request-ID`, `Content-Security-Policy`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, and structured sanitized JSON logs.
   - `SlidingWindowRateLimiter` protects `/api/swarm/dispatch` and `/api/simulate/disruption`.
   - Optional `ADMIN_API_KEY` guard (`X-Admin-Key` / `Authorization: Bearer`) protects mutating actions when set.
   - `AutonomousMonitor` runs inside FastAPI `lifespan`, refreshing Open-Meteo weather telemetry, advancing `EN_ROUTE` fleet & procurement progress, and diffing 6 world-state trigger signals before automatically invoking the swarm (bounded by a 20s cooldown).
3. **5-Agent Collaborative Swarm (`backend/agents/`)**:
   - **Stage 1 (Concurrent)**: Sentinel, Inventory (+ Procurement), and Fleet agents run concurrently inside `ThreadPoolExecutor(max_workers=3)` to reduce end-to-end network wall-clock time vs sequential Gemini round-trips.
   - **Stage 2 (Sequential Routing)**: Router reads Sentinel hazards + Depot/Camp assignments to compute A* safe primary and backup paths with continuous risk scoring in `[1.0, 10.0]`.
   - **Stage 3 (Coordinator + Bounded Negotiation)**: Coordinator synthesizes dispatches; `SwarmOrchestrator._validate_coordinator_draft` runs constraint checks and, on failure (overloaded truck, stock exceeded, blocked/missing route, fuel range violation), emits `RevisionRequest` objects up to 2 rounds back to the responsible agent (`Inventory`, `Fleet`, or `Router`) before re-synthesizing.
4. **Deterministic Constraint Engine (`backend/engine/`)**:
   - Thread-safe (`threading.RLock`) world state for 4 Hyderabad depots, 4 Telangana regional suppliers, 6 fleet vehicles (2 seeded `EN_ROUTE` on arterial corridors at baseline), 5 relief camps, and a 13-node / 20-edge weighted road graph.
   - External getters (`get_depot`, `get_camp`, `get_vehicle`, `get_snapshot`) return Pydantic deep copies; internal mutators stay inside lock boundaries.

---

## 2. Autonomy & Negotiation Loop

```mermaid
sequenceDiagram
    autonumber
    participant Mon as AutonomousMonitor (10s tick)
    participant Eng as SimulationEngine + WeatherManager
    participant S1 as Stage 1 Parallel (Sentinel / Inventory / Fleet)
    participant Rtr as Safe Route Optimizer (A*)
    participant Crd as Coordinator + Validator (max 2 rounds)
    participant UI as SSE EventBroadcaster -> Dashboard

    Mon->>Eng: Refresh weather (Open-Meteo or Simulated) & step EN_ROUTE fleet/procurement
    Mon->>Eng: Diff world snapshot against MonitorBaseline
    alt Trigger detected & cooldown >= 20s
        Mon->>S1: Run concurrent Stage 1 agents (Gemini or Fallback)
        S1->>Rtr: Hazard zones + Depot allocations + Ranked trucks
        Rtr->>Crd: Safe primary/backup polylines & risk scores [1.0..10.0]
        loop Bounded Revision Loop (<= 2 rounds)
            Crd->>Crd: _validate_coordinator_draft() checks payload, stock, range, BLOCKED edges
            alt Constraint failure detected
                Crd-->>S1: Send RevisionRequest (Inventory / Fleet / Router)
                S1-->>Crd: Revised allocation / vehicle / corridor
            end
        end
        Crd->>Eng: Apply dispatches (reserve stock if Risk > 7, commit if <= 7) + place ProcurementOrders
        Mon->>UI: Broadcast SSE swarm event & autonomous feed entry
    end
```

---

## 3. Reserve / Commit / Release & Procurement Lifecycle

1. **Dispatch Risk Governance**:
   - When `route_risk_score <= 7.0`: status is `APPROVED`, depot `inventory` is deducted immediately, `stock_committed=True`, and the camp's `fulfilled` counters increase immediately.
   - When `route_risk_score > 7.0`: status is `REQUIRES_HUMAN_APPROVAL`, stock is placed in `depot.reserved` (`stock_committed=False`), and the vehicle enters `REROUTING` pending human action:
     - **Approve** (`POST /api/dispatches/{id}/approve`): commits `reserved` -> deducted, marks `APPROVED`, sets vehicle `EN_ROUTE`.
     - **Override** (`POST /api/dispatches/{id}/override`): switches to lower-risk `backup_route`, commits `reserved` stock, marks `OVERRIDDEN`, sets vehicle `EN_ROUTE`.
     - **Reject** (`POST /api/dispatches/{id}/reject`): releases `reserved` stock back to `available`, reverts camp fulfilment credit, frees vehicle back to `IDLE`.
2. **Closed-Loop Supplier Replenishment**:
   - During supply shortages (`CAMP_SURGE_AND_STOCKOUT`), the Inventory agent pairs unmet camp demands with optimal regional suppliers (`SUP-MED`, `SUP-SAN`, `SUP-YAD`, `SUP-MAH`) ranked by stock availability, safe graph travel time, and supplier reliability (`0..1`).
   - Placing a `ProcurementOrder` deducts supplier stock cleanly (`>= 0`); simulation ticks advance orders `PLACED -> IN_TRANSIT -> RECEIVED` and credit receiving depot inventory.
   - On the next `AutonomousMonitor` tick, detecting replenished depot stock alongside unmet camp demand automatically fires a follow-up swarm dispatch cycle to close the shortfall.
