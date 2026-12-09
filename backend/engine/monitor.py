"""Autonomous background monitor, trigger diff engine, and SSE broadcaster."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from backend.agents.orchestrator import SwarmOrchestrator
from backend.agents.schemas import SwarmCycleResponse
from backend.engine.constants import WEATHER_DELTA_TRIGGER_THRESHOLD
from backend.engine.models import RoadStatus, VehicleStatus, WorldSnapshot
from backend.engine.simulator import SimulationEngine

logger = logging.getLogger(__name__)

LOW_STOCK_THRESHOLDS: dict[str, int] = {
    "water_liters": 1500,
    "trauma_kits": 80,
    "food_rations": 1000,
    "portable_generators": 5,
}


@dataclass
class MonitorBaseline:
    """Compact digest of world state used to diff trigger conditions across ticks."""

    hazard_edges: set[str]
    weather_severity: int
    depot_low_stock: set[tuple[str, str]]
    depot_total_units: dict[str, int]
    camp_signatures: dict[str, tuple[str, int, int, int, int]]


class EventBroadcaster:
    """Thread-safe async pub-sub dispatcher for Server-Sent Events (SSE)."""

    def __init__(self) -> None:
        self._subscribers: set[tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]] = set()
        self._lock = asyncio.Lock()

    async def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        """Register a new SSE subscriber queue bound to the active event loop."""
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=32)
        async with self._lock:
            self._subscribers.add((loop, queue))
        return queue

    async def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        """Remove an SSE subscriber queue on disconnect."""
        async with self._lock:
            self._subscribers = {
                (loop, q) for (loop, q) in self._subscribers if q is not queue
            }

    def publish(self, event_type: str, payload: dict[str, Any]) -> None:
        """Broadcast an event safely to all active SSE subscriber queues."""
        message = {"event": event_type, "data": payload}
        for loop, queue in list(self._subscribers):
            if loop.is_closed():
                continue

            def _enqueue(q: asyncio.Queue[dict[str, Any]] = queue, msg: dict[str, Any] = message) -> None:
                if q.full():
                    with contextlib.suppress(asyncio.QueueEmpty):
                        q.get_nowait()
                with contextlib.suppress(asyncio.QueueFull):
                    q.put_nowait(msg)

            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(_enqueue)


class AutonomousMonitor:
    """Periodically inspects live world state and autonomously triggers the swarm."""

    def __init__(
        self,
        engine: SimulationEngine,
        orchestrator: SwarmOrchestrator,
        broadcaster: EventBroadcaster,
        *,
        enabled: bool = True,
        interval_seconds: float = 10.0,
        cooldown_seconds: float = 20.0,
        on_swarm_cycle: Callable[[SwarmCycleResponse], None] | None = None,
        weather_refresher: Callable[[SimulationEngine], bool] | None = None,
    ) -> None:
        self.engine = engine
        self.orchestrator = orchestrator
        self.broadcaster = broadcaster
        self.enabled = enabled
        self.interval_seconds = max(1.0, float(interval_seconds))
        self.cooldown_seconds = max(0.0, float(cooldown_seconds))
        self.on_swarm_cycle = on_swarm_cycle
        self.weather_refresher = weather_refresher

        self._task: asyncio.Task[None] | None = None
        self._running = False
        self._last_swarm_mono: float = -10_000.0
        self.last_check_at: str | None = None
        self.last_trigger_at: str | None = None
        self.last_trigger_reason: str | None = None
        self.total_autonomous_cycles: int = 0
        self.autonomous_events: list[dict[str, Any]] = []
        self._baseline: MonitorBaseline = self._build_baseline(self.engine.get_snapshot())

    def _build_baseline(self, snap: WorldSnapshot) -> MonitorBaseline:
        """Build a compact state digest for detecting hazard, weather, stock, and demand diffs."""
        hazard_edges = {
            e.id for e in snap.edges if e.status in (RoadStatus.BLOCKED, RoadStatus.FLOODED)
        }
        depot_low: set[tuple[str, str]] = set()
        depot_totals: dict[str, int] = {}
        for d in snap.depots:
            inv = d.inventory.as_dict()
            depot_totals[d.id] = sum(inv.values())
            for item, threshold in LOW_STOCK_THRESHOLDS.items():
                if inv[item] < threshold:
                    depot_low.add((d.id, item))

        camp_sigs = {
            c.id: (
                c.severity.value,
                c.demands.water_liters,
                c.demands.trauma_kits,
                c.demands.food_rations,
                c.demands.portable_generators,
            )
            for c in snap.camps
        }
        return MonitorBaseline(
            hazard_edges=hazard_edges,
            weather_severity=snap.weather.severity_score,
            depot_low_stock=depot_low,
            depot_total_units=depot_totals,
            camp_signatures=camp_sigs,
        )

    def capture_baseline(self, reset_cooldown: bool = False) -> None:
        """Snapshot current world state as evaluated baseline."""
        self._baseline = self._build_baseline(self.engine.get_snapshot())
        if reset_cooldown:
            self._last_swarm_mono = -10_000.0

    def _detect_hazard_and_stock_triggers(self, current: MonitorBaseline) -> list[str]:
        """Detect newly blocked/flooded corridors, major weather spikes, and low depot stock."""
        triggers: list[str] = []
        new_hazards = sorted(current.hazard_edges - self._baseline.hazard_edges)
        if new_hazards:
            triggers.append(f"New hazard edges ({', '.join(new_hazards[:4])})")
        if abs(current.weather_severity - self._baseline.weather_severity) >= WEATHER_DELTA_TRIGGER_THRESHOLD:
            triggers.append(
                f"Weather severity shifted {self._baseline.weather_severity}->{current.weather_severity}/10"
            )
        new_low = sorted(current.depot_low_stock - self._baseline.depot_low_stock)
        if new_low:
            formatted = [f"{dep}:{item}" for dep, item in new_low[:3]]
            triggers.append(f"Low depot stock ({', '.join(formatted)})")
        return triggers

    def _detect_camp_and_vehicle_triggers(
        self, current: MonitorBaseline, current_snap: WorldSnapshot
    ) -> list[str]:
        """Detect camp severity escalation, demand surges, active routes hitting hazards, and replenishment."""
        triggers: list[str] = []
        for camp_id, cur_sig in current.camp_signatures.items():
            prev_sig = self._baseline.camp_signatures.get(camp_id)
            if prev_sig is None:
                triggers.append(f"New relief camp {camp_id}")
            elif cur_sig[0] != prev_sig[0]:
                triggers.append(f"Camp {camp_id} severity changed {prev_sig[0]}->{cur_sig[0]}")
            elif any(cur_sig[i] > prev_sig[i] for i in range(1, 5)):
                triggers.append(f"Camp {camp_id} demand surged")

        for vehicle in current_snap.vehicles:
            if vehicle.status not in (VehicleStatus.EN_ROUTE, VehicleStatus.REROUTING):
                continue
            hit = sorted(set(vehicle.route_edge_ids) & current.hazard_edges)
            if hit:
                triggers.append(f"Vehicle {vehicle.id} route intersects hazard ({', '.join(hit[:2])})")

        has_unmet = any(c.remaining_demands().total_units() > 0 for c in current_snap.camps)
        replenished = any(
            current.depot_total_units.get(d_id, 0) > self._baseline.depot_total_units.get(d_id, 0)
            for d_id in current.depot_total_units
        )
        if has_unmet and replenished:
            triggers.append("New stock available to close unmet camp shortfalls")
        return triggers

    def detect_triggers(self, snap: WorldSnapshot | None = None) -> list[str]:
        """Diff current state against baseline and return descriptive trigger causes."""
        current_snap = snap or self.engine.get_snapshot()
        current = self._build_baseline(current_snap)
        return self._detect_hazard_and_stock_triggers(current) + self._detect_camp_and_vehicle_triggers(
            current, current_snap
        )

    def _record_autonomous_cycle(
        self, swarm_result: SwarmCycleResponse, reason: str, now_iso: str
    ) -> None:
        """Record monitor audit event, update cooldown timestamp, and publish SSE update."""
        self._last_swarm_mono = time.monotonic()
        self.last_trigger_at = now_iso
        self.last_trigger_reason = reason
        self.total_autonomous_cycles += 1
        self.autonomous_events.insert(
            0,
            {
                "timestamp": now_iso,
                "swarm_id": swarm_result.swarm_id,
                "trigger_reason": reason,
                "dispatches_count": len(swarm_result.dispatches),
                "execution_mode": swarm_result.execution_mode,
            },
        )
        self.autonomous_events = self.autonomous_events[:20]
        self.capture_baseline(reset_cooldown=False)
        if self.on_swarm_cycle is not None:
            self.on_swarm_cycle(swarm_result)
        self.broadcaster.publish(
            "swarm",
            {"swarm": swarm_result.model_dump(), "monitor": self.get_status()},
        )

    async def run_tick(self) -> SwarmCycleResponse | None:
        """Run one monitor cycle: refresh weather, advance fleet, evaluate triggers."""
        now_iso = datetime.now(UTC).isoformat()
        self.last_check_at = now_iso

        if self.weather_refresher is not None:
            try:
                await asyncio.to_thread(self.weather_refresher, self.engine)
            except Exception as exc:
                logger.warning("Weather refresh skipped during monitor tick: %s", exc)

        # Server-driven fleet motion replaces frontend polling timer
        snapshot = await asyncio.to_thread(self.engine.advance_fleet_tick, 8.0)

        triggers = self.detect_triggers(snapshot) if self.enabled else []
        if triggers and (time.monotonic() - self._last_swarm_mono) >= self.cooldown_seconds:
            reason = f"Auto-Monitor: {'; '.join(triggers[:3])}"
            swarm_result = await self.orchestrator.run_swarm_cycle_async(
                trigger_reason=reason,
                use_cache=False,
            )
            self._record_autonomous_cycle(swarm_result, reason, now_iso)
            return swarm_result

        self.broadcaster.publish(
            "snapshot",
            {"snapshot": snapshot.model_dump(), "monitor": self.get_status()},
        )
        return None

    async def _loop(self) -> None:
        self._running = True
        try:
            while self._running:
                await asyncio.sleep(self.interval_seconds)
                if not self._running:
                    break
                try:
                    await self.run_tick()
                except Exception as exc:
                    logger.warning("Autonomous monitor tick error: %s", exc)
        except asyncio.CancelledError:
            pass
        finally:
            self._running = False

    def start(self) -> None:
        """Start the background monitor loop inside the running asyncio event loop."""
        if self._task is None or self._task.done():
            self._running = True
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        """Stop the background monitor loop gracefully."""
        self._running = False
        if self._task is not None and not self._task.done():
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        self._task = None

    def set_enabled(self, enabled: bool | None = None) -> dict[str, Any]:
        """Toggle or explicitly set autonomous trigger evaluation."""
        self.enabled = (not self.enabled) if enabled is None else bool(enabled)
        self.broadcaster.publish("monitor", {"monitor": self.get_status()})
        return self.get_status()

    def get_status(self) -> dict[str, Any]:
        """Return observable monitor status for /api/monitor/status and UI."""
        return {
            "enabled": self.enabled,
            "running": self._running,
            "interval_seconds": self.interval_seconds,
            "cooldown_seconds": self.cooldown_seconds,
            "last_check_at": self.last_check_at,
            "last_trigger_at": self.last_trigger_at,
            "last_trigger_reason": self.last_trigger_reason,
            "total_autonomous_cycles": self.total_autonomous_cycles,
            "autonomous_events": list(self.autonomous_events),
        }
