# AegisSwarm Changelog

Summary of all engineering phases completed on **AegisSwarm** (`Autonomous-Emergency-Response-Supply-Chain-Logistics-Swarm`):

## Phase 1 — Repository Hygiene & Secrets Protection
- Expanded `.gitignore` to exclude virtualenvs, `node_modules/`, `__pycache__/`, `.pytest_cache/`, `.env`, `.env.*` (preserving `.env.example`), `frontend/dist/`, and `*.log`.
- Untracked cached artifacts and pinned exact runtime packages in `backend/requirements.txt` and dev tooling (`pytest`, `pytest-asyncio`, `pytest-cov`, `httpx`, `ruff`) in `requirements-dev.txt`.
- Added `pytest.ini`, MIT `LICENSE`, `scripts/check_no_secrets.py`, and secret-scan test coverage in `tests/test_hygiene.py`.

## Phase 2 — Core Correctness & Honest Telemetry Fixes
- Replaced fixed route risk floors (`7.25`/`6.8`) in `backend/engine/graph.py` with a continuous scoring model `[1.0, 10.0]` sensitive to average/max flood risk, weather severity, flooded edges, low-lying/arterial topology, and distance/ETA.
- Replaced deceptive fallback tool-call traces in `backend/agents/orchestrator.py` with explicit `inspection_mode` (`"llm_function_calling"` vs `"deterministic_engine_read"`), separating `tools_called` from `engine_reads`.
- Added Reserve / Commit / Release depot stock accounting (`Depot.reserved`, `DispatchOrder.stock_committed`, `POST /api/dispatches/{dispatch_id}/reject`, UI Reject button) for high-risk dispatches awaiting human review.
- Removed hardcoded `TRK-01` teleportation on `BRIDGE_COLLAPSE` and hardcoded `142 ms` baseline latency; seeded `TRK-01` and `TRK-05` `EN_ROUTE` on arterial corridors; updated entity getters to return deep copies (`_get_*_mut` internal lock helpers).

## Phase 3 — Gemini Resilience, Concurrency, Caching & Rate Limiting
- Passed `gemini_timeout_seconds` into `google.genai.types.HttpOptions(timeout=...)` in milliseconds; removed unverified hardcoded model names in favor of `GEMINI_FLASH_MODEL`, `GEMINI_PRO_MODEL`, and `GEMINI_FALLBACK_MODELS`.
- Added exponential-backoff retries (`429`/`503`), single-call tool+schema attempt with 2-phase fallback, concurrent Stage 1 execution (`ThreadPoolExecutor(max_workers=3)`), and a 10-second SHA-256 world-state response cache.
- Added sliding-window per-IP rate limiting returning HTTP `429` with `Retry-After` on `/api/swarm/dispatch` and `/api/simulate/disruption`.

## Phase 4 — Autonomous Monitor Loop & SSE Streaming
- Implemented `backend/engine/monitor.py` (`AutonomousMonitor` + `EventBroadcaster`) running on FastAPI lifespan (`AUTO_MONITOR_ENABLED`, `AUTO_MONITOR_INTERVAL_SECONDS`), tracking 6 trigger-diff conditions with a `20s` cooldown and server-side fleet advancement.
- Added `GET /api/monitor/status`, `POST /api/monitor/toggle`, and `GET /api/events/stream` Server-Sent Events (SSE), plus frontend `EventSource` subscription with polling fallback and Auto-Monitor header/feed controls.

## Phase 5 — Live Weather Provider with Safe Fallback
- Added `backend/engine/weather_provider.py` (`OpenMeteoProvider` 5s timeout / 5-minute TTL cache, `SimulatedProvider`, documented severity formula `map_open_meteo_to_severity`, and `WeatherManager`).
- Wired `WEATHER_SOURCE=auto|live|simulated`, `/api/health` active `weather_source` indicator, and `LIVE` / `SIMULATED` UI badges with active scenario override.

## Phase 6 — Regional Suppliers & Procurement Closed Loop
- Added `Supplier` and `ProcurementOrder` (`PLACED | IN_TRANSIT | RECEIVED | CANCELLED`) models and 4 regional Telangana suppliers (`SUP-MED`, `SUP-SAN`, `SUP-YAD`, `SUP-MAH`).
- Extended Inventory fallback and Gemini outputs with `procurement_orders`, wired depot replenishment ticks on receipt, exposed `GET /api/suppliers` and `GET /api/procurement`, and added purple supplier pins and a Procurement Orders UI section.

## Phase 7 — Bounded Multi-Agent Collaboration Loop
- Added bounded `<= 2`-round post-Coordinator constraint validation (`_validate_coordinator_draft`) emitting typed `RevisionRequest` feedback to `Inventory`, `Fleet`, and `Router` across both Gemini and fallback solvers.
- Populated `negotiation_log` and structured `conflicts_resolved` with round numbers and added the Negotiation & Revision Rounds timeline in `SwarmPanel.jsx`.

## Phase 8 — Automated Testing, CI & Lint Gates
- Configured `pyproject.toml` Ruff rules (`E`, `F`, `I`, `UP`, `B`, `SIM`), fixed all lint warnings, and expanded `tests/test_swarm.py` to achieve >90% backend coverage (`pytest-cov --cov-fail-under=80`).
- Added Vitest + React Testing Library test suite (`frontend/src/App.test.jsx`) and GitHub Actions workflow (`.github/workflows/ci.yml`).

## Phase 9 — Security & API Hardening
- Added `backend/api/middleware.py` with pure ASGI `SecurityHeadersAndRequestIDMiddleware` (`X-Request-ID`, CSP, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`), secret-scrubbed structured JSON logging, and safe CORS credential resolution.
- Added strict Pydantic input constraints (`extra="forbid"`, length/regex path bounds), global non-leaking 500 JSON exception handler, optional `ADMIN_API_KEY` guard (`X-Admin-Key` / `Authorization: Bearer`) paired with `VITE_ADMIN_API_KEY` in `client.js`, readiness block in `/api/health`, and counters in `/api/metrics`.

## Phase 10 — Frontend Accessibility & Resilience Polish
- Added `MapErrorBoundary.jsx`, loading skeletons across KPI strip, map canvas, and reasoning panel, and the **Telemetry Provenance** transparency strip (`SIMULATED`, `LIVE`, `GEMINI`, `FALLBACK`).
- Enforced WCAG AA color contrast (`#5F6368`, `#8C4B00`, `#137333`, `#9A3412`), keyboard `focus-visible` outlines, `prefers-reduced-motion`, ARIA marker/legend semantics, `aria-live="polite"` regions, responsive `360px`+ header wrapping, and automated `axe-core` audit assertions in Vitest.

## Phase 11 — Deployment & Submission Documentation
- Configured FastAPI SPA static serving of `frontend/dist` without shadowing `/api/*`, plus multi-stage non-root `Dockerfile`, `.dockerignore`, `docker-compose.yml`, `Makefile`, and Google Cloud Run Secret Manager deployment guide (`deploy/cloudrun.md`).
- Rewrote `README.md`, exported `docs/architecture.svg`, and added `docs/ARCHITECTURE.md` and `docs/DEMO.md`.

## Notes on Uncompleted / Adjusted Optional Items
- **`mypy` static type check:** `mypy` was omitted from `requirements-dev.txt` because PyPI did not provide a binary wheel cleanly in this Python 3.14 Windows environment; full Ruff lint checks (`E`, `F`, `I`, `UP`, `B`, `SIM`) and strict runtime Pydantic v2 validation are enforced instead.
- **Standalone browser Lighthouse CLI audit:** Replaced in automated CI by `axe-core` accessibility auditing inside `frontend/src/App.test.jsx` plus manual WCAG AA contrast and `360px` responsive overflow fixes.
