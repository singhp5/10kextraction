"""Instrumented Google Gemini client with per-call token, latency, cost tracking, and transient retry."""

from __future__ import annotations

import os
import time
from typing import Type, TypeVar

from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel

from .schemas import LLMCallLog

T = TypeVar("T", bound=BaseModel)

# Published Gemini Flash-Lite / Flash pricing (USD per 1M tokens) for consistent cost accounting.
MODEL_PRICING_PER_1M: dict[str, dict[str, float]] = {
    "gemini-3.1-flash-lite": {"input": 0.075, "output": 0.30, "cached": 0.01875},
    "gemini-3.5-flash-lite": {"input": 0.10, "output": 0.40, "cached": 0.025},
    "gemini-3.5-flash": {"input": 0.30, "output": 2.50, "cached": 0.075},
    "gemini-2.5-flash-lite": {"input": 0.10, "output": 0.40, "cached": 0.025},
    "gemini-2.5-flash": {"input": 0.30, "output": 2.50, "cached": 0.075},
    "gemini-2.5-pro": {"input": 1.25, "output": 10.00, "cached": 0.3125},
}


def estimate_cost_usd(
    model: str, input_tokens: int, output_tokens: int, cached_tokens: int = 0
) -> float:
    pricing = MODEL_PRICING_PER_1M.get(model)
    if pricing is None:
        for k, v in MODEL_PRICING_PER_1M.items():
            if model.startswith(k):
                pricing = v
                break
    if pricing is None:
        pricing = {"input": 0.10, "output": 0.40, "cached": 0.025}
    uncached_in = max(0, input_tokens - cached_tokens)
    cost = (
        (uncached_in * pricing["input"])
        + (cached_tokens * pricing["cached"])
        + (output_tokens * pricing["output"])
    ) / 1_000_000.0
    return round(cost, 6)


class InstrumentedGeminiClient:
    """Thin wrapper over google-genai enforcing structured JSON output, retries, and full telemetry."""

    def __init__(self, api_key: str | None = None, timeout_ms: int = 45000) -> None:
        load_dotenv()
        resolved_key = (
            api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        )
        if not resolved_key:
            raise RuntimeError(
                "Missing GEMINI_API_KEY (or GOOGLE_API_KEY). Set it in your environment or .env file."
            )
        self._client = genai.Client(
            api_key=resolved_key,
            http_options=types.HttpOptions(timeout=timeout_ms),
        )

    def generate_structured(
        self,
        *,
        stage: str,
        model: str,
        system_instruction: str,
        user_prompt: str,
        response_schema: Type[T],
        thinking_budget: int = 0,
        temperature: float = 0.0,
        max_retries: int = 4,
    ) -> tuple[T, LLMCallLog]:
        config_kwargs: dict = {
            "system_instruction": system_instruction,
            "temperature": temperature,
            "response_mime_type": "application/json",
            "response_schema": response_schema,
        }
        if "3." in model:
            level = (
                "MINIMAL"
                if thinking_budget <= 0
                else ("LOW" if thinking_budget <= 512 else "MEDIUM")
            )
            config_kwargs["thinking_config"] = types.ThinkingConfig(thinking_level=level)
        elif "2.5" in model:
            config_kwargs["thinking_config"] = types.ThinkingConfig(
                thinking_budget=thinking_budget
            )

        last_exc: Exception | None = None
        response = None
        wall_ms = 0.0

        for attempt in range(max_retries):
            t0 = time.perf_counter()
            try:
                response = self._client.models.generate_content(
                    model=model,
                    contents=user_prompt,
                    config=types.GenerateContentConfig(**config_kwargs),
                )
                wall_ms = (time.perf_counter() - t0) * 1000.0
                break
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                msg = str(exc)
                transient = any(code in msg for code in ("503", "429", "504", "UNAVAILABLE", "RESOURCE_EXHAUSTED"))
                if transient and attempt < max_retries - 1:
                    time.sleep(1.5 * (2**attempt))
                    continue
                raise

        if response is None:
            assert last_exc is not None
            raise last_exc

        usage = getattr(response, "usage_metadata", None)
        in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
        cand_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
        thought_tok = int(getattr(usage, "thoughts_token_count", 0) or 0)
        out_tok = cand_tok + thought_tok
        cached_tok = int(getattr(usage, "cached_content_token_count", 0) or 0)
        total_tok = int(getattr(usage, "total_token_count", 0) or (in_tok + out_tok))

        log = LLMCallLog(
            stage=stage,
            model=model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cached_tokens=cached_tok,
            total_tokens=total_tok,
            wall_clock_ms=round(wall_ms, 2),
            estimated_cost_usd=estimate_cost_usd(model, in_tok, out_tok, cached_tok),
        )

        parsed: T
        if getattr(response, "parsed", None) is not None and isinstance(
            response.parsed, response_schema
        ):
            parsed = response.parsed
        else:
            raw_json = response.text or "{}"
            parsed = response_schema.model_validate_json(raw_json)

        return parsed, log
