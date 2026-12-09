"""Weighted Hyderabad/Telangana road graph and A* safe-routing solver."""

from __future__ import annotations

import heapq
import math
from collections.abc import Iterable

from backend.engine.constants import (
    MAX_ROUTE_RISK_SCORE,
    MIN_ROUTE_RISK_SCORE,
    SEVERE_WEATHER_ROUTING_THRESHOLD,
)
from backend.engine.models import RoadEdge, RoadNode, RoadStatus, RouteOption


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Calculate great-circle distance in kilometers between two coordinates."""
    earth_radius_km = 6371.0
    d_lat = math.radians(lat2 - lat1)
    d_lng = math.radians(lng2 - lng1)
    a = (
        math.sin(d_lat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(d_lng / 2) ** 2
    )
    return 2 * earth_radius_km * math.asin(min(1.0, math.sqrt(a)))


class RoadGraph:
    """Bidirectional weighted road network supporting hazard-aware A* pathfinding."""

    def __init__(self, nodes: Iterable[RoadNode], edges: Iterable[RoadEdge]) -> None:
        self.nodes: dict[str, RoadNode] = {node.id: node for node in nodes}
        self.edges: dict[str, RoadEdge] = {edge.id: edge for edge in edges}
        self.adjacency: dict[str, list[tuple[str, RoadEdge]]] = {
            node_id: [] for node_id in self.nodes
        }
        for edge in self.edges.values():
            if edge.source in self.adjacency and edge.target in self.adjacency:
                self.adjacency[edge.source].append((edge.target, edge))
                self.adjacency[edge.target].append((edge.source, edge))

    def get_hazard_edges(self) -> tuple[list[RoadEdge], list[RoadEdge]]:
        """Return (blocked_edges, flooded_edges) currently in the network."""
        blocked = [e for e in self.edges.values() if e.status == RoadStatus.BLOCKED]
        flooded = [e for e in self.edges.values() if e.status == RoadStatus.FLOODED]
        return blocked, flooded

    def _edge_traversal_cost(
        self,
        edge: RoadEdge,
        weather_severity: int,
        exclude_flooded: bool,
        penalized_edge_ids: set[str] | None = None,
    ) -> float | None:
        """Compute effective traversal cost, returning None for impassable edges."""
        if edge.status == RoadStatus.BLOCKED:
            return None
        if exclude_flooded and edge.status == RoadStatus.FLOODED:
            return None

        cost = edge.base_time_min
        # Mildly penalize flood-prone corridors as weather severity increases
        if weather_severity >= SEVERE_WEATHER_ROUTING_THRESHOLD:
            cost += edge.flood_risk_level * (weather_severity - 5) * 0.65

        if edge.status == RoadStatus.FLOODED:
            # Heavily penalize flooded segments when fallback traversal is allowed
            cost = cost * 3.8 + edge.flood_risk_level * 4.5 + 20.0

        if penalized_edge_ids and edge.id in penalized_edge_ids:
            cost *= 2.8

        return cost

    def _edge_eta_minutes(self, edge: RoadEdge, weather_severity: int) -> float:
        """Estimate realistic travel time on an edge given weather and flood status."""
        multiplier = 1.0 + max(0, weather_severity - 3) * 0.04
        if edge.status == RoadStatus.FLOODED:
            multiplier += 0.85
        return edge.base_time_min * multiplier

    def _compute_route_risk(
        self,
        edges_used: list[RoadEdge],
        weather_severity: int,
    ) -> float:
        """Compute continuous route risk score in [1.0, 10.0] without flat floors."""
        if not edges_used:
            return round(
                min(MAX_ROUTE_RISK_SCORE, max(MIN_ROUTE_RISK_SCORE, 1.0 + weather_severity * 0.45)),
                2,
            )

        edge_count = len(edges_used)
        avg_flood_risk = sum(e.flood_risk_level for e in edges_used) / edge_count
        max_flood_risk = max(e.flood_risk_level for e in edges_used)
        flooded_count = sum(1 for e in edges_used if e.status == RoadStatus.FLOODED)
        low_lying_ratio = sum(1 for e in edges_used if e.is_low_lying) / edge_count
        arterial_ratio = sum(1 for e in edges_used if e.is_primary_arterial) / edge_count
        total_distance_km = sum(e.distance_km for e in edges_used)
        total_eta_min = sum(self._edge_eta_minutes(e, weather_severity) for e in edges_used)

        # Flood vulnerability amplifies nonlinearly as storm severity escalates
        flood_weight = 0.14 + 0.032 * weather_severity
        hazard_exposure = (
            flood_weight * (avg_flood_risk + max_flood_risk)
            + 0.28 * weather_severity
        )
        flood_penalty = flooded_count * 1.35
        topology_exposure = (
            low_lying_ratio * (0.45 + 0.08 * weather_severity)
            + arterial_ratio * (0.35 + 0.05 * weather_severity)
        )
        length_exposure = min(0.95, total_distance_km * 0.018 + total_eta_min * 0.008)

        score = 0.55 + hazard_exposure + flood_penalty + topology_exposure + length_exposure
        return round(min(MAX_ROUTE_RISK_SCORE, max(MIN_ROUTE_RISK_SCORE, score)), 2)

    def _assemble_coordinates(
        self,
        node_ids: list[str],
        edge_ids: list[str],
    ) -> list[list[float]]:
        """Build continuous [lat, lng] polyline following node traversal order."""
        if not node_ids:
            return []
        if not edge_ids:
            node = self.nodes[node_ids[0]]
            return [[node.lat, node.lng]]

        coords: list[list[float]] = []
        for idx, edge_id in enumerate(edge_ids):
            edge = self.edges[edge_id]
            start_node = node_ids[idx]
            seg_coords = (
                list(edge.coordinates)
                if edge.coordinates
                else [
                    [self.nodes[edge.source].lat, self.nodes[edge.source].lng],
                    [self.nodes[edge.target].lat, self.nodes[edge.target].lng],
                ]
            )
            if edge.source != start_node:
                seg_coords = list(reversed(seg_coords))

            if coords and seg_coords:
                # Avoid duplicate junction point
                coords.extend(seg_coords[1:])
            else:
                coords.extend(seg_coords)
        return coords

    def _reconstruct_route_option(
        self,
        end_node: str,
        came_from: dict[str, tuple[str, RoadEdge]],
        weather_severity: int,
    ) -> RouteOption:
        """Build a scored RouteOption from A* predecessor pointers."""
        node_ids: list[str] = [end_node]
        edges_used: list[RoadEdge] = []
        cursor = end_node
        while cursor in came_from:
            prev_node, edge = came_from[cursor]
            node_ids.append(prev_node)
            edges_used.append(edge)
            cursor = prev_node
        node_ids.reverse()
        edges_used.reverse()

        edge_ids = [e.id for e in edges_used]
        distance_km = round(sum(e.distance_km for e in edges_used), 2)
        eta_minutes = round(
            sum(self._edge_eta_minutes(e, weather_severity) for e in edges_used),
            1,
        )
        route_risk = self._compute_route_risk(edges_used, weather_severity)
        uses_flooded = any(e.status == RoadStatus.FLOODED for e in edges_used)

        blocked, flooded = self.get_hazard_edges()
        used_set = set(edge_ids)
        avoided = [
            f"{e.id} ({e.name}: {e.status.value})"
            for e in (blocked + flooded)
            if e.id not in used_set
        ]

        return RouteOption(
            node_ids=node_ids,
            edge_ids=edge_ids,
            coordinates=self._assemble_coordinates(node_ids, edge_ids),
            distance_km=distance_km,
            eta_minutes=eta_minutes,
            route_risk_score=route_risk,
            uses_flooded_segments=uses_flooded,
            avoided_hazards=avoided,
        )

    def _identity_route_option(self, start_node: str) -> RouteOption:
        node = self.nodes[start_node]
        blocked, flooded = self.get_hazard_edges()
        return RouteOption(
            node_ids=[start_node],
            edge_ids=[],
            coordinates=[[node.lat, node.lng]],
            distance_km=0.0,
            eta_minutes=0.0,
            route_risk_score=1.0,
            uses_flooded_segments=False,
            avoided_hazards=[e.id for e in blocked + flooded],
        )

    def _run_astar(
        self,
        start_node: str,
        end_node: str,
        weather_severity: int,
        exclude_flooded: bool,
        penalized_edge_ids: set[str] | None = None,
    ) -> RouteOption | None:
        """Execute A* shortest safe-path search between two graph nodes."""
        if start_node not in self.nodes or end_node not in self.nodes:
            return None
        if start_node == end_node:
            return self._identity_route_option(start_node)

        goal = self.nodes[end_node]

        def heuristic(node_id: str) -> float:
            n = self.nodes[node_id]
            return haversine_km(n.lat, n.lng, goal.lat, goal.lng) * 0.75

        open_heap: list[tuple[float, float, str]] = [(heuristic(start_node), 0.0, start_node)]
        g_score: dict[str, float] = {start_node: 0.0}
        came_from: dict[str, tuple[str, RoadEdge]] = {}
        closed: set[str] = set()

        while open_heap:
            _, current_g, current = heapq.heappop(open_heap)
            if current == end_node:
                return self._reconstruct_route_option(end_node, came_from, weather_severity)
            if current in closed:
                continue

            closed.add(current)
            for neighbor, edge in self.adjacency.get(current, []):
                if neighbor in closed:
                    continue
                step_cost = self._edge_traversal_cost(
                    edge,
                    weather_severity=weather_severity,
                    exclude_flooded=exclude_flooded,
                    penalized_edge_ids=penalized_edge_ids,
                )
                if step_cost is not None and (tentative_g := current_g + step_cost) < g_score.get(neighbor, float("inf")):
                    g_score[neighbor] = tentative_g
                    came_from[neighbor] = (current, edge)
                    heapq.heappush(open_heap, (tentative_g + heuristic(neighbor), tentative_g, neighbor))

        return None

    def find_safe_route(
        self,
        start_node: str,
        end_node: str,
        weather_severity: int = 3,
        allow_flooded_fallback: bool = True,
        penalized_edge_ids: set[str] | None = None,
    ) -> RouteOption | None:
        """Find safest feasible path, strictly excluding BLOCKED segments."""
        dry_route = self._run_astar(
            start_node=start_node,
            end_node=end_node,
            weather_severity=weather_severity,
            exclude_flooded=True,
            penalized_edge_ids=penalized_edge_ids,
        )
        if dry_route is not None:
            return dry_route

        if allow_flooded_fallback:
            return self._run_astar(
                start_node=start_node,
                end_node=end_node,
                weather_severity=weather_severity,
                exclude_flooded=False,
                penalized_edge_ids=penalized_edge_ids,
            )
        return None

    def find_primary_and_backup_routes(
        self,
        start_node: str,
        end_node: str,
        weather_severity: int = 3,
    ) -> tuple[RouteOption | None, RouteOption | None]:
        """Compute optimal primary route and a distinct backup detour when available."""
        primary = self.find_safe_route(
            start_node=start_node,
            end_node=end_node,
            weather_severity=weather_severity,
            allow_flooded_fallback=True,
        )
        if primary is None:
            return None, None

        if len(primary.edge_ids) <= 1:
            return primary, None

        # Penalize all primary edges so A* explores an alternate corridor
        penalized = set(primary.edge_ids)
        backup = self.find_safe_route(
            start_node=start_node,
            end_node=end_node,
            weather_severity=weather_severity,
            allow_flooded_fallback=True,
            penalized_edge_ids=penalized,
        )
        if backup and backup.edge_ids == primary.edge_ids:
            # Try strictly excluding the middle edge of primary route to force a true detour
            mid_edge = self.edges[primary.edge_ids[len(primary.edge_ids) // 2]]
            orig_status = mid_edge.status
            mid_edge.status = RoadStatus.BLOCKED
            try:
                forced_alt = self.find_safe_route(
                    start_node=start_node,
                    end_node=end_node,
                    weather_severity=weather_severity,
                    allow_flooded_fallback=True,
                )
            finally:
                mid_edge.status = orig_status
            backup = forced_alt if forced_alt and forced_alt.edge_ids != primary.edge_ids else None

        return primary, backup
