"""Centralized domain thresholds, limits, and WMO meteorological constants."""

from __future__ import annotations

# Safety & HITL Governance Thresholds
# Dispatches scoring above 7.0/10 route risk require explicit human sign-off or backup rerouting.
HUMAN_APPROVAL_RISK_THRESHOLD: float = 7.0
MIN_ROUTE_RISK_SCORE: float = 1.0
MAX_ROUTE_RISK_SCORE: float = 10.0

# Road Graph & Routing Thresholds
SEVERE_WEATHER_ROUTING_THRESHOLD: int = 6
FLOOD_WATCH_RISK_THRESHOLD: int = 7

# Fleet Payload & Dispatch Progress Constants
DEFAULT_TRUCK_PAYLOAD_CAP_KG: float = 5800.0
PAYLOAD_SAFETY_MARGIN: float = 0.96
PAYLOAD_SCALE_SAFETY_FACTOR: float = 0.97
FULL_PROGRESS_PCT: float = 100.0

# Multi-Agent Swarm Orchestration & Caching Limits
MAX_NEGOTIATION_ROUNDS: int = 2
MAX_RESPONSE_CACHE_ENTRIES: int = 64

# Autonomous Monitor Trigger Thresholds
WEATHER_DELTA_TRIGGER_THRESHOLD: int = 2

# Open-Meteo WMO Weather Code & Severity Mapping Constants
WMO_THUNDERSTORM_CODE_MIN: int = 95
WMO_HEAVY_RAIN_MIN: int = 63
WMO_HEAVY_RAIN_MAX: int = 82
WMO_LIGHT_RAIN_MIN: int = 51
WMO_LIGHT_RAIN_MAX: int = 61
FLOOD_WARNING_SEVERITY_MIN: int = 7
FLOOD_WARNING_RAINFALL_MM_HR: float = 40.0
