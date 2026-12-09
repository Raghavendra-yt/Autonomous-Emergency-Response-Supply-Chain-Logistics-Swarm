"""Gemini 2.5 SDK execution wrapper with Function Calling + Structured Outputs."""

from __future__ import annotations

import logging
import time
from typing import Any, Callable, TypeVar

from google import genai
from google.genai import types
from pydantic import BaseModel

from backend.config import Settings, get_settings

T = TypeVar("T", bound=BaseModel)
logger = logging.getLogger(__name__)


class GeminiAgentRunner:
    """Executes Gemini specialist/coordinator agents with automatic fallback."""

    _FLASH_FALLBACKS = ("gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.6-flash", "gemini-3.8-flash")
    _PRO_FALLBACKS = ("gemini-4-hydrogen", "gemini-3.8-flash", "gemini-3.5-flash")

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._client: genai.Client | None = None
        self.last_model_used: str = ""
        if self.settings.gemini_enabled:
            self._client = genai.Client(api_key=self.settings.gemini_api_key)

    def _candidate_models(self, model_name: str) -> list[str]:
        """Build ordered list of candidate models so deprecated 2.5 models upgrade gracefully."""
        pool = self._PRO_FALLBACKS if "pro" in model_name.lower() else self._FLASH_FALLBACKS
        candidates = [model_name]
        for alt in pool:
            if alt not in candidates:
                candidates.append(alt)
        return candidates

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
        """Run a Gemini agent using Function Calling + Structured Output, or fallback safely.

        Returns:
            (validated_output, execution_mode, latency_ms)
        """
        start_ns = time.perf_counter_ns()
        self.last_model_used = model_name

        if force_fallback or self._client is None:
            result = fallback_fn()
            latency_ms = max(1, int((time.perf_counter_ns() - start_ns) / 1_000_000))
            return result, "fallback", latency_ms

        last_exc: Exception | None = None
        for candidate_model in self._candidate_models(model_name):
            try:
                # Phase 1: Function Calling to inspect live SimulationEngine state
                if tools:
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
                else:
                    tool_resp = self._client.models.generate_content(
                        model=candidate_model,
                        contents=user_prompt,
                        config=types.GenerateContentConfig(
                            system_instruction=system_instruction,
                            temperature=0.1,
                        ),
                    )
                inspection_notes = tool_resp.text or "Tool inspection completed."

                # Phase 2: Structured Output synthesis strictly conforming to Pydantic schema
                schema_prompt = (
                    f"{user_prompt}\n\n"
                    f"LIVE TOOL INSPECTION FINDINGS:\n{inspection_notes}\n\n"
                    "Return a single JSON object strictly matching the requested schema. "
                    "Do not invent IDs, coordinates, or stock numbers outside the inspected tool data."
                )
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

                parsed = getattr(structured_resp, "parsed", None)
                if isinstance(parsed, output_schema):
                    validated = parsed
                elif structured_resp.text:
                    validated = output_schema.model_validate_json(structured_resp.text)
                else:
                    raise ValueError("Empty structured response from Gemini model.")

                self.last_model_used = candidate_model
                latency_ms = max(1, int((time.perf_counter_ns() - start_ns) / 1_000_000))
                return validated, "gemini", latency_ms

            except Exception as exc:
                last_exc = exc
                err_str = str(exc)
                # Retry next candidate only when model is unavailable/deprecated/overloaded
                if any(code in err_str for code in ("404", "NOT_FOUND", "503", "UNAVAILABLE")):
                    logger.info(
                        "Model %s unavailable for %s (%s); trying next compatible Gemini model.",
                        candidate_model,
                        output_schema.__name__,
                        err_str[:120],
                    )
                    continue
                break

        logger.warning(
            "Gemini execution fell back to deterministic solver for %s (%s): %s",
            output_schema.__name__,
            model_name,
            last_exc,
        )
        result = fallback_fn()
        latency_ms = max(1, int((time.perf_counter_ns() - start_ns) / 1_000_000))
        return result, "fallback", latency_ms
