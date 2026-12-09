"""Security headers, request ID propagation, CORS resolution, and structured JSON logging."""

from __future__ import annotations

import contextvars
import json
import logging
import re
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

request_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")

_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_SECRET_PATTERNS = [
    re.compile(r"AIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"AQ\.[0-9A-Za-z_-]{20,}"),
    re.compile(r"(GEMINI_API_KEY|ADMIN_API_KEY|X-Admin-Key)\s*[:=]\s*[^\s,;\"']+", re.IGNORECASE),
]

CSP_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com data:; "
    "img-src 'self' data: blob: https://tile.openstreetmap.org https://*.tile.openstreetmap.org; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)


def sanitize_log_text(text: str) -> str:
    """Scrub potential API keys or credential assignments from log strings."""
    cleaned = text
    for pattern in _SECRET_PATTERNS:
        cleaned = pattern.sub("[REDACTED]", cleaned)
    return cleaned


class StructuredJsonFormatter(logging.Formatter):
    """Formats Python log records as structured single-line JSON with secret redaction."""

    def format(self, record: logging.LogRecord) -> str:
        """Render a log record as single-line JSON with secret redaction."""
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "request_id": getattr(record, "request_id", request_id_ctx.get()),
            "message": sanitize_log_text(record.getMessage()),
        }
        for attr in ("method", "path", "status_code", "duration_ms"):
            val = getattr(record, attr, None)
            if val is not None:
                payload[attr] = val
        if record.exc_info and record.exc_info[0] is not None:
            payload["exception_type"] = record.exc_info[0].__name__
        return json.dumps(payload, default=str)


def configure_logging(level_name: str = "INFO") -> None:
    """Configure root logger to emit structured sanitized JSON logs."""
    root = logging.getLogger()
    level = getattr(logging, level_name.upper(), logging.INFO)
    root.setLevel(level)

    handler = logging.StreamHandler()
    handler.setFormatter(StructuredJsonFormatter())
    root.handlers.clear()
    root.addHandler(handler)


def resolve_cors_config(cors_origins: list[str]) -> tuple[list[str], bool]:
    """Return normalized CORS origins and ensure wildcard '*' never pairs with credentials."""
    origins = [origin.strip() for origin in cors_origins if origin and origin.strip()]
    if not origins:
        return [], False
    has_wildcard = any(origin == "*" for origin in origins)
    allow_credentials = not has_wildcard
    return origins, allow_credentials


class SecurityHeadersAndRequestIDMiddleware:
    """Pure ASGI middleware adding request IDs, security headers, and safe access logs."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._logger = logging.getLogger("aegisswarm.http")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers_dict = {
            k.decode("latin-1").lower(): v.decode("latin-1")
            for k, v in scope.get("headers", [])
        }
        incoming_id = headers_dict.get("x-request-id", "").strip()
        req_id = incoming_id if _SAFE_REQUEST_ID_RE.fullmatch(incoming_id) else uuid.uuid4().hex[:16]

        scope.setdefault("state", {})["request_id"] = req_id
        token = request_id_ctx.set(req_id)

        start_ns = time.perf_counter_ns()
        status_code = 500
        method = str(scope.get("method", "GET"))
        path = str(scope.get("path", "/"))

        async def send_with_headers(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message.get("status", 200))
                raw_headers: list[tuple[bytes, bytes]] = list(message.get("headers", []))
                existing_keys = {k.lower() for k, _ in raw_headers}
                inject = {
                    b"x-request-id": req_id.encode("latin-1"),
                    b"x-content-type-options": b"nosniff",
                    b"x-frame-options": b"DENY",
                    b"referrer-policy": b"strict-origin-when-cross-origin",
                    b"permissions-policy": b"geolocation=(), microphone=(), camera=()",
                    b"content-security-policy": CSP_POLICY.encode("latin-1"),
                }
                for key_bytes, val_bytes in inject.items():
                    if key_bytes not in existing_keys:
                        raw_headers.append((key_bytes, val_bytes))
                message = {**message, "headers": raw_headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        finally:
            duration_ms = round((time.perf_counter_ns() - start_ns) / 1_000_000, 2)
            self._logger.info(
                "HTTP request completed",
                extra={
                    "request_id": req_id,
                    "method": method,
                    "path": path,
                    "status_code": status_code,
                    "duration_ms": duration_ms,
                },
            )
            request_id_ctx.reset(token)
