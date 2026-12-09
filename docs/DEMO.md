# AegisSwarm — 2-Minute Live Judge Demo Script

Follow this sequence to demonstrate AegisSwarm end-to-end in under two minutes (works with or without a live `GEMINI_API_KEY`).

---

## Pre-Flight Check (Before Presenting)
1. Start the server cleanly:
   - Single-container / built mode: `uvicorn backend.main:app --port 8080` (with `frontend/dist` built) and open `http://localhost:8080`.
   - Or two-terminal dev mode: `uvicorn backend.main:app --reload --port 8000` + `cd frontend && npm run dev` on `http://localhost:5173`.
2. Point out the **Telemetry Provenance** strip at the bottom of the header:
   - **Grid & Fleet:** `SIMULATED` (Hyderabad grid, 4 depots, 4 suppliers, 5 camps, 6 trucks — 2 already `EN_ROUTE`).
   - **Weather Feed:** `LIVE` (when Open-Meteo is reachable under `WEATHER_SOURCE=auto`) or `SIMULATED`.
   - **Swarm Engine:** `GEMINI READY` / `FALLBACK`.
   - **Auto-Monitor Loop:** `LIVE` (`Auto-Monitor: ON` polling every 10s over SSE).

---

## Step 1: Baseline Command Center Overview (0:00 – 0:25)
- Point out `TRK-01` and `TRK-05` actively moving along corridors on the Leaflet tactical map, and purple `SUP-*` Telangana supplier markers outside the metro ring.
- Click depot **`HYD-N`** or camp **`MUSI`** on the map to open its live inventory/demand detail overlay. Close the card (`X`).
- Note `Swarm Decision Latency (ms)` starts at `0 ms` before any manual or autonomous dispatch cycle has run.

## Step 2: Autonomous Flash Flood & High-Risk HITL Governance (0:25 – 1:05)
- Click **"Trigger Flash Flood"** (`FLASH_FLOOD`).
- **What to highlight:**
  1. Flooded river corridors turn dashed red (`#D93025`) on the map, weather jumps to `9/10` (`SIMULATED` override while active), and routes re-solve around outer bypass corridors (`Risk > 7.0` rendered as amber caution corridors).
  2. Switch to **Swarm Trace** in the right panel and expand an agent card:
     - Shows **real** `LLM Tools Called` (when Gemini executed function calls) vs **Deterministic Engine Read** (`engine_reads` + `fallback_reason`) — never faked tool telemetry.
     - Shows `Negotiation & Revision Rounds` if any constraint triggered Coordinator -> Specialist refinement.
  3. Point to the yellow **High-Risk Dispatch Governance (`Risk > 7.0`)** card:
     - Click **"Override Route"** (switches to the lower-risk backup corridor and commits reserved stock) OR **"Reject Dispatch"** (releases reserved stock back to depot inventory and resets the truck to `IDLE` — open **Depots & Logs** tab to confirm zero negative stock).

## Step 3: Mid-Journey Arterial Reroute (1:05 – 1:30)
- Click **"Reset Simulation"**, then wait 2 seconds or immediately click **"Simulate Bridge Blockade"** (`BRIDGE_COLLAPSE`).
- **What to highlight:**
  - `EDGE-LB-MUSI` / `EDGE-SEC-MALK` primary bridges become `BLOCKED`.
  - Active trucks seeded `EN_ROUTE` (`TRK-01` / `TRK-05`) divert mid-journey via safe Outer Ring Road / Shamshabad links with zero `BLOCKED` edges in any primary dispatch route.

## Step 4: Surge Stockout -> Multi-Depot Split + Supplier Procurement (1:30 – 2:00)
- Click **"Trigger Demand Surge"** (`CAMP_SURGE_AND_STOCKOUT`).
- **What to highlight:**
  1. `DEP-SEC` trauma kits drop to `0`; Inventory agent splits fulfillment across `DEP-HYD-N`, `DEP-SHM`, and `DEP-BHG`.
  2. Unmet regional shortfalls trigger `Procurement Orders` (`PLACED` from Medchal/Sangareddy/Yadadri/Maheshwaram suppliers) visible under the **Dispatches** tab (`Procurement Orders`).
  3. Optionally advance fleet ticks (**"Step Fleet"**) or wait for `AutonomousMonitor`: procurement orders transition to `RECEIVED`, replenishing depot inventory cleanly with zero negative supplier or depot counts.
