"""Gemini SDK execution wrapper with timeouts, backoff retries, and fallback."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

from google import genai
from google.genai import types
from pydantic import BaseModel, ValidationError

from backend.config import Settings, get_settings

T = TypeVar("T", bound=BaseModel)
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AgentRunResult(Generic[T]):
    """Thread-safe result bundle returned by GeminiAgentRunner."""

    output: T
    execution_mode: str
    latency_ms: int
    model_used: str
    fallback_reason: str | None = None


def _is_transient_rate_or_capacity_error(exc: Exception) -> bool:
    """Return True for HTTP 429 / 503 transient capacity errors eligible for backoff."""
    msg = str(exc).upper()
    return any(
        token in msg
        for token in ("429", "503", "RESOURCE_EXHAUSTED", "UNAVAILABLE", "RATE LIMIT")
    )


def _is_model_unavailable_error(exc: Exception) -> bool:
    """Return True when a configured model ID is deprecated/not found."""
    msg = str(exc).upper()
    return "404" in msg or "NOT_FOUND" in msg


def _is_unsupported_combined_tools_error(exc: Exception) -> bool:
    """Return True when single-call tools+schema fails and should fall back to 2-phase mode."""
    if isinstance(exc, (ValidationError, ValueError)):
        return True
    msg = str(exc).upper()
    return "400" in msg or "INVALID_ARGUMENT" in msg or "UNSUPPORTED" in msg


_TOKEN_ERROR_MESSAGES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("429", "RESOURCE_EXHAUSTED"), "Gemini rate limit (429) exceeded after retries"),
    (("503", "UNAVAILABLE"), "Gemini service unavailable (503) after retries"),
    (("404", "NOT_FOUND"), "Configured Gemini model unavailable (404)"),
)


@dataclass(frozen=True)
class _ModelAttemptSpec(Generic[T]):
    """Encapsulated invocation parameters reused across candidate Gemini model attempts."""

    system_instruction: str
    user_prompt: str
    tools: list[Callable[..., Any]]
    output_schema: type[T]
    start_ns: int


def _classify_fallback_reason(exc: Exception | None) -> str:
    """Produce a concise, secret-free diagnostic reason for deterministic fallback."""
    if exc is None:
        return "Deterministic fallback solver selected"
    msg_upper = str(exc).upper()
    reason = f"Gemini API fallback ({type(exc).__name__})"
    if isinstance(exc, TimeoutError) or "TIMEOUT" in msg_upper:
        reason = f"Gemini request timed out ({type(exc).__name__})"
    elif isinstance(exc, ValidationError) or "JSON" in msg_upper:
        reason = f"Structured schema/JSON validation failed ({type(exc).__name__})"
    else:
        for tokens, label in _TOKEN_ERROR_MESSAGES:
            if any(tok in msg_upper for tok in tokens):
                reason = label
                break
    return reason


class GeminiAgentRunner:
    """Executes Gemini specialist/coordinator agents with timeout, retry, and fallback."""

    def __init__(
        self,
        settings: Settings | None = None,
        retry_backoff_base_seconds: float = 0.12,
        max_retries: int = 1,
        rate_limit_cooldown_seconds: float = 15.0,
    ) -> None:
        self.settings = settings or get_settings()
        self.retry_backoff_base_seconds = retry_backoff_base_seconds
        self.max_retries = max_retries
        self.rate_limit_cooldown_seconds = max(0.0, float(rate_limit_cooldown_seconds))
        self._cooldown_lock = threading.Lock()
        self._quota_cooldown_until: float = 0.0
        self._client: genai.Client | None = None
        if self.settings.gemini_enabled:
            timeout_ms = max(1000, int(self.settings.gemini_timeout_seconds * 1000))
            self._client = genai.Client(
                api_key=self.settings.gemini_api_key,
                http_options=types.HttpOptions(timeout=timeout_ms),
            )

    def _in_quota_cooldown(self) -> bool:
        """Return True while the process-local 429 cooldown circuit breaker is active."""
        if self.rate_limit_cooldown_seconds <= 0:
            return False
        with self._cooldown_lock:
            return time.monotonic() < self._quota_cooldown_until

    def _activate_quota_cooldown(self) -> None:
        """Trip the short fast-fallback cooldown timer after repeated 429 rate limits."""
        if self.rate_limit_cooldown_seconds <= 0:
            return
        with self._cooldown_lock:
            self._quota_cooldown_until = time.monotonic() + self.rate_limit_cooldown_seconds

    def reset_quota_cooldown(self) -> None:
        """Clear any active 429 fast-fallback cooldown window."""
        with self._cooldown_lock:
            self._quota_cooldown_until = 0.0

    @staticmethod
    def _build_fallback_result(
        fallback_fn: Callable[[], T],
        model_used: str,
        reason: str,
        start_ns: int,
    ) -> AgentRunResult[T]:
        """Run the deterministic fallback solver and wrap output in AgentRunResult."""
        result = fallback_fn()
        latency_ms = max(1, int((time.perf_counter_ns() - start_ns) / 1_000_000))
        return AgentRunResult(
            output=result,
            execution_mode="fallback",
            latency_ms=latency_ms,
            model_used=model_used,
            fallback_reason=reason,
        )

    def _candidate_models(self, primary_model: str) -> list[str]:
        """Build candidate models purely from env-configured primary and fallback lists."""
        candidates = [primary_model]
        for alt in self.settings.gemini_fallback_models:
            cleaned = alt.strip()
            if cleaned and cleaned not in candidates:
                candidates.append(cleaned)
        return candidates

    def _parse_structured_response(
        self,
        response: Any,
        output_schema: type[T],
    ) -> T:
        """Validate Gemini response against the target Pydantic schema."""
        parsed = getattr(response, "parsed", None)
        if isinstance(parsed, output_schema):
            return parsed
        text = getattr(response, "text", None)
        if text:
            return output_schema.model_validate_json(text)
        raise ValueError("Empty structured response from Gemini model.")

    def _invoke_model_once(
        self,
        *,
        candidate_model: str,
        system_instruction: str,
        user_prompt: str,
        tools: list[Callable[..., Any]],
        output_schema: type[T],
    ) -> T:
        """Execute combined tool+schema call if supported, else clean 2-phase call."""
        assert self._client is not None
        if tools:
            try:
                combined_resp = self._client.models.generate_content(
                    model=candidate_model,
                    contents=user_prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=(
                            f"{system_instruction}\n"
                            "Call the provided inspection tools first to read live simulation "
                            "state, then output a single JSON object matching the response schema."
                        ),
                        tools=tools,
                        automatic_function_calling=types.AutomaticFunctionCallingConfig(
                            maximum_remote_calls=6
                        ),
                        response_mime_type="application/json",
                        response_schema=output_schema,
                        temperature=0.1,
                    ),
                )
                return self._parse_structured_response(combined_resp, output_schema)
            except Exception as combined_exc:
                if not _is_unsupported_combined_tools_error(combined_exc):
                    raise

            # 2-phase fallback when a model/endpoint separates function calling & response_schema
            tool_resp = self._client.models.generate_content(
                model=candidate_model,
                contents=user_prompt,
                config=types.GenerateContentConfig(
                    system_instruction=(
                        f"{system_instruction}\n"
                        "Always call the provided inspection tools first to inspect real-time "
                        "engine telemetry before producing conclusions."
                    ),
                    tools=tools,
                    automatic_function_calling=types.AutomaticFunctionCallingConfig(
                        maximum_remote_calls=6
                    ),
                    temperature=0.1,
                ),
            )
            inspection_notes = getattr(tool_resp, "text", None) or "Tool inspection completed."
            schema_prompt = (
                f"{user_prompt}\n\n"
                f"LIVE TOOL INSPECTION FINDINGS:\n{inspection_notes}\n\n"
                "Return a single JSON object strictly matching the requested schema. "
                "Do not invent IDs, coordinates, or stock numbers outside the inspected tool data."
            )
        else:
            schema_prompt = user_prompt

        structured_resp = self._client.models.generate_content(
            model=candidate_model,
            contents=schema_prompt,
            config=types.GenerateContentConfig(
                system_instruction=system_instruction,
                response_mime_type="application/json",
                response_schema=output_schema,
                temperature=0.1,
            ),
        )
        return self._parse_structured_response(structured_resp, output_schema)

    def _attempt_candidate_models(
        self,
        primary_model: str,
        spec: _ModelAttemptSpec[T],
    ) -> tuple[AgentRunResult[T] | None, Exception | None]:
        """Try env-configured candidate models with bounded exponential backoff retries."""
        last_exc: Exception | None = None
        for candidate_model in self._candidate_models(primary_model):
            for attempt in range(self.max_retries + 1):
                try:
                    validated = self._invoke_model_once(
                        candidate_model=candidate_model,
                        system_instruction=spec.system_instruction,
                        user_prompt=spec.user_prompt,
                        tools=spec.tools,
                        output_schema=spec.output_schema,
                    )
                    latency_ms = max(1, int((time.perf_counter_ns() - spec.start_ns) / 1_000_000))
                    return (
                        AgentRunResult(
                            output=validated,
                            execution_mode="gemini",
                            latency_ms=latency_ms,
                            model_used=candidate_model,
                            fallback_reason=None,
                        ),
                        None,
                    )
                except Exception as exc:
                    last_exc = exc
                    if _is_transient_rate_or_capacity_error(exc) and attempt < self.max_retries:
                        if self.retry_backoff_base_seconds > 0:
                            time.sleep(self.retry_backoff_base_seconds * (2**attempt))
                        continue
                    break

            if last_exc is not None and not (
                _is_model_unavailable_error(last_exc)
                or _is_transient_rate_or_capacity_error(last_exc)
            ):
                break
        return None, last_exc

    def run_structured_agent_detailed(
        self,
        *,
        model_name: str,
        system_instruction: str,
        user_prompt: str,
        tools: list[Callable[..., Any]],
        output_schema: type[T],
        fallback_fn: Callable[[], T],
        force_fallback: bool = False,
    ) -> AgentRunResult[T]:
        """Run an agent via Gemini with timeout, backoff retries, and deterministic fallback."""
        start_ns = time.perf_counter_ns()

        if force_fallback:
            return self._build_fallback_result(
                fallback_fn, model_name, "Deterministic mode requested", start_ns
            )
        if self._client is None:
            return self._build_fallback_result(
                fallback_fn, model_name, "GEMINI_API_KEY not configured", start_ns
            )
        if self._in_quota_cooldown():
            return self._build_fallback_result(
                fallback_fn,
                model_name,
                "Gemini 429 quota cooldown active; deterministic fallback active",
                start_ns,
            )

        spec = _ModelAttemptSpec(
            system_instruction=system_instruction,
            user_prompt=user_prompt,
            tools=tools,
            output_schema=output_schema,
            start_ns=start_ns,
        )
        success_result, last_exc = self._attempt_candidate_models(model_name, spec)
        if success_result is not None:
            return success_result

        reason = _classify_fallback_reason(last_exc)
        if "429" in reason:
            self._activate_quota_cooldown()
        logger.warning(
            "Gemini execution fell back to deterministic solver for %s (%s): %s",
            output_schema.__name__,
            model_name,
            reason,
        )
        return self._build_fallback_result(fallback_fn, model_name, reason, start_ns)

    def run_structured_agent(
        self,
        *,
        model_name: str,
        system_instruction: str,
        user_prompt: str,
        tools: list[Callable[..., Any]],
        output_schema: type[T],
        fallback_fn: Callable[[], T],
        force_fallback: bool = False,
    ) -> tuple[T, str, int]:
        """Compatibility wrapper returning (validated_output, execution_mode, latency_ms)."""
        res = self.run_structured_agent_detailed(
            model_name=model_name,
            system_instruction=system_instruction,
            user_prompt=user_prompt,
            tools=tools,
            output_schema=output_schema,
            fallback_fn=fallback_fn,
            force_fallback=force_fallback,
        )
        return res.output, res.execution_mode, res.latency_ms
