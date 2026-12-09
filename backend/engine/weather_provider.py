"""Live weather integration (Open-Meteo) with 5-minute cache and safe simulator fallback."""

from __future__ import annotations

import logging
import threading
import time
from abc import ABC, abstractmethod
from typing import Any, Literal

import httpx

from backend.engine.constants import (
    FLOOD_WARNING_RAINFALL_MM_HR,
    FLOOD_WARNING_SEVERITY_MIN,
    WMO_HEAVY_RAIN_MAX,
    WMO_HEAVY_RAIN_MIN,
    WMO_LIGHT_RAIN_MAX,
    WMO_LIGHT_RAIN_MIN,
    WMO_THUNDERSTORM_CODE_MIN,
)
from backend.engine.models import WeatherTelemetry
from backend.engine.seed_data import build_seed_weather
from backend.engine.simulator import SimulationEngine

logger = logging.getLogger(__name__)

HYDERABAD_LAT = 17.3850
HYDERABAD_LNG = 78.4867
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"


def map_open_meteo_to_severity(
    rainfall_mm_hr: float,
    wind_kph: float,
    weather_code: int,
) -> int:
    """Map meteorological measurements to severity score [1, 10].

    Formula:
        severity = clamp(
            1, 10,
            round(1.0 + min(6.0, rain / 12.0) + min(2.0, wind / 35.0) + code_bonus)
        )
    where code_bonus is +2.0 for thunderstorms (>=95), +1.0 for moderate/heavy rain
    (63..82), and +0.5 for drizzle/light rain (51..61).
    """
    rain_component = min(6.0, max(0.0, rainfall_mm_hr / 12.0))
    wind_component = min(2.0, max(0.0, wind_kph / 35.0))
    if weather_code >= WMO_THUNDERSTORM_CODE_MIN:
        code_bonus = 2.0
    elif WMO_HEAVY_RAIN_MIN <= weather_code <= WMO_HEAVY_RAIN_MAX:
        code_bonus = 1.0
    elif WMO_LIGHT_RAIN_MIN <= weather_code <= WMO_LIGHT_RAIN_MAX:
        code_bonus = 0.5
    else:
        code_bonus = 0.0

    raw = 1.0 + rain_component + wind_component + code_bonus
    return round(min(10.0, max(1.0, raw)))


class WeatherProvider(ABC):
    """Abstract meteorological telemetry provider."""

    source_name: Literal["LIVE", "SIMULATED"]

    @abstractmethod
    def fetch_weather(self) -> WeatherTelemetry:
        """Fetch current regional WeatherTelemetry."""


class SimulatedProvider(WeatherProvider):
    """Deterministic local weather telemetry provider (no network required)."""

    source_name: Literal["LIVE", "SIMULATED"] = "SIMULATED"

    def fetch_weather(self) -> WeatherTelemetry:
        weather = build_seed_weather()
        weather.source = "SIMULATED"
        return weather


class OpenMeteoProvider(WeatherProvider):
    """Free Open-Meteo API provider for Hyderabad (17.3850, 78.4867)."""

    source_name: Literal["LIVE", "SIMULATED"] = "LIVE"

    def __init__(self, timeout_seconds: float = 5.0) -> None:
        self.timeout_seconds = timeout_seconds

    def fetch_weather(self) -> WeatherTelemetry:
        params = {
            "latitude": HYDERABAD_LAT,
            "longitude": HYDERABAD_LNG,
            "current": "precipitation,wind_speed_10m,weather_code",
        }
        with httpx.Client(timeout=self.timeout_seconds) as client:
            response = client.get(OPEN_METEO_URL, params=params)
            response.raise_for_status()
            payload: Any = response.json()

        if not isinstance(payload, dict) or not isinstance(payload.get("current"), dict):
            raise ValueError("Malformed Open-Meteo response: missing 'current' object.")

        current = payload["current"]
        if "precipitation" not in current or "wind_speed_10m" not in current:
            raise ValueError("Malformed Open-Meteo response: missing precipitation/wind fields.")

        rainfall = float(current["precipitation"])
        wind_kph = float(current["wind_speed_10m"])
        weather_code = int(current.get("weather_code", 0))
        if rainfall < 0 or wind_kph < 0:
            raise ValueError("Invalid negative weather readings from Open-Meteo.")

        severity = map_open_meteo_to_severity(rainfall, wind_kph, weather_code)
        flood_warning = (
            severity >= FLOOD_WARNING_SEVERITY_MIN or rainfall >= FLOOD_WARNING_RAINFALL_MM_HR
        )
        advisory = (
            f"Live Open-Meteo feed (WMO {weather_code}): {rainfall:.1f} mm/hr precipitation, "
            f"{wind_kph:.1f} km/h wind."
        )
        if flood_warning:
            advisory = f"SEVERE WEATHER ALERT: {advisory}"

        return WeatherTelemetry(
            region="Hyderabad & Musi River Basin",
            severity_score=severity,
            rainfall_mm_hr=round(rainfall, 2),
            wind_kph=round(wind_kph, 2),
            flood_warning=flood_warning,
            advisory=advisory,
            source="LIVE",
        )


class WeatherManager:
    """Manages WEATHER_SOURCE (auto | live | simulated), 5-min caching, and disruption overrides."""

    def __init__(
        self,
        source_mode: str = "auto",
        cache_ttl_seconds: float = 300.0,
        live_provider: WeatherProvider | None = None,
        simulated_provider: WeatherProvider | None = None,
    ) -> None:
        normalized = source_mode.strip().lower()
        self.source_mode = normalized if normalized in ("auto", "live", "simulated") else "auto"
        self.cache_ttl_seconds = cache_ttl_seconds
        self.live_provider = live_provider or OpenMeteoProvider(timeout_seconds=5.0)
        self.simulated_provider = simulated_provider or SimulatedProvider()
        self.active_source: Literal["LIVE", "SIMULATED"] = "SIMULATED"
        self._lock = threading.Lock()
        self._cached_live: tuple[float, WeatherTelemetry] | None = None

    def get_weather(self) -> WeatherTelemetry:
        """Return current weather with 5-minute live caching and safe simulator fallback."""
        if self.source_mode == "simulated":
            self.active_source = "SIMULATED"
            return self.simulated_provider.fetch_weather()

        now = time.monotonic()
        with self._lock:
            if self._cached_live is not None:
                cached_at, cached_weather = self._cached_live
                if now - cached_at <= self.cache_ttl_seconds:
                    self.active_source = "LIVE"
                    return cached_weather.model_copy()

        try:
            live_weather = self.live_provider.fetch_weather()
            with self._lock:
                self._cached_live = (time.monotonic(), live_weather.model_copy())
            self.active_source = "LIVE"
            return live_weather
        except Exception as exc:
            logger.warning("Live weather fetch failed (%s); falling back to simulator.", exc)
            self.active_source = "SIMULATED"
            return self.simulated_provider.fetch_weather()

    def refresh_engine_weather(self, engine: SimulationEngine) -> bool:
        """Update SimulationEngine weather unless an emergency disruption override is active."""
        snap = engine.get_snapshot()
        if snap.active_disruption is not None:
            return False
        telemetry = self.get_weather()
        engine.set_weather(telemetry)
        return True
