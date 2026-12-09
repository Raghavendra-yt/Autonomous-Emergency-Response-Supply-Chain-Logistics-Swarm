"""Strict configuration management for AegisSwarm."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel, Field

ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(ROOT_DIR / ".env")

_PLACEHOLDER_KEYS = {
    "",
    "your_gemini_api_key_here",
    "your-api-key",
    "changeme",
    "none",
    "null",
}

_MODEL_ALIAS_MAP = {
    "gemini-3.5-flash": "gemini-2.5-flash",
    "gemini-3.5-flash-lite": "gemini-2.5-flash-lite",
    "gemini-4-hydrogen": "gemini-2.5-pro",
}


def normalize_gemini_model(raw: str, default: str) -> str:
    """Normalize configured Gemini model identifiers onto verified Gemini 2.x names."""
    cleaned = raw.strip() or default
    return _MODEL_ALIAS_MAP.get(cleaned.lower(), cleaned)


class Settings(BaseModel):
    """Application settings loaded from environment variables."""

    gemini_api_key: str = Field(default="")
    gemini_flash_model: str = Field(default="gemini-2.5-flash")
    gemini_pro_model: str = Field(default="gemini-2.5-pro")
    gemini_fallback_models: list[str] = Field(default_factory=list)
    gemini_timeout_seconds: float = Field(default=25.0)
    swarm_cache_ttl_seconds: float = Field(default=10.0)
    app_env: str = Field(default="development")
    log_level: str = Field(default="INFO")
    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:4173",
            "http://127.0.0.1:4173",
        ]
    )
    rate_limit_per_minute: int = Field(default=6, ge=1)
    auto_monitor_enabled: bool = Field(default=True)
    auto_monitor_interval_seconds: float = Field(default=10.0, ge=1.0)
    weather_source: str = Field(default="auto")
    admin_api_key: str = Field(default="")

    @property
    def gemini_enabled(self) -> bool:
        """Return True only when a non-placeholder GEMINI_API_KEY is configured."""
        cleaned = self.gemini_api_key.strip()
        return bool(cleaned) and cleaned.lower() not in _PLACEHOLDER_KEYS


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Load and cache runtime configuration from environment variables."""
    raw_origins = os.getenv(
        "CORS_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173,http://localhost:4173,http://127.0.0.1:4173",
    )
    origins = [origin.strip() for origin in raw_origins.split(",") if origin.strip()]
    raw_fallbacks = os.getenv("GEMINI_FALLBACK_MODELS", "")
    fallback_models = list(
        dict.fromkeys(
            normalize_gemini_model(m, "gemini-2.5-flash-lite")
            for m in raw_fallbacks.split(",")
            if m.strip()
        )
    )
    return Settings(
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_flash_model=normalize_gemini_model(
            os.getenv("GEMINI_FLASH_MODEL", "gemini-2.5-flash"), "gemini-2.5-flash"
        ),
        gemini_pro_model=normalize_gemini_model(
            os.getenv("GEMINI_PRO_MODEL", "gemini-2.5-pro"), "gemini-2.5-pro"
        ),
        gemini_fallback_models=fallback_models,
        gemini_timeout_seconds=float(os.getenv("GEMINI_TIMEOUT_SECONDS", "25.0")),
        swarm_cache_ttl_seconds=float(os.getenv("SWARM_CACHE_TTL_SECONDS", "10.0")),
        app_env=os.getenv("APP_ENV", "development").strip() or "development",
        log_level=os.getenv("LOG_LEVEL", "INFO").strip() or "INFO",
        cors_origins=origins,
        rate_limit_per_minute=int(os.getenv("RATE_LIMIT_PER_MINUTE", "6")),
        auto_monitor_enabled=os.getenv("AUTO_MONITOR_ENABLED", "true").strip().lower()
        not in {"0", "false", "no", "off"},
        auto_monitor_interval_seconds=float(
            os.getenv("AUTO_MONITOR_INTERVAL_SECONDS", "10.0")
        ),
        weather_source=os.getenv("WEATHER_SOURCE", "auto").strip().lower() or "auto",
        admin_api_key=os.getenv("ADMIN_API_KEY", "").strip(),
    )
