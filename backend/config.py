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


class Settings(BaseModel):
    """Application settings loaded from environment variables."""

    gemini_api_key: str = Field(default="")
    gemini_flash_model: str = Field(default="gemini-2.5-flash")
    gemini_pro_model: str = Field(default="gemini-2.5-pro")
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
    gemini_timeout_seconds: float = Field(default=25.0)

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
    return Settings(
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_flash_model=os.getenv("GEMINI_FLASH_MODEL", "gemini-2.5-flash").strip()
        or "gemini-2.5-flash",
        gemini_pro_model=os.getenv("GEMINI_PRO_MODEL", "gemini-2.5-pro").strip()
        or "gemini-2.5-pro",
        app_env=os.getenv("APP_ENV", "development").strip() or "development",
        log_level=os.getenv("LOG_LEVEL", "INFO").strip() or "INFO",
        cors_origins=origins,
        gemini_timeout_seconds=float(os.getenv("GEMINI_TIMEOUT_SECONDS", "25.0")),
    )
