import json
import os
import time
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from backend.app.config import settings
from backend.app.services.llm.base import LLMProvider, LLMResponse
from backend.app.services.llm.hf_local import _extract_json_object

SchemaT = TypeVar("SchemaT", bound=BaseModel)

_GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

_GEMINI_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-2.0-flash": (0.10, 0.40),
    "gemini-1.5-flash": (0.075, 0.30),
    "gemini-1.5-pro": (1.25, 5.00),
}


def _estimate_gemini_cost(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    rates = _GEMINI_PRICING_PER_1M.get(model)
    if rates is None:
        return 0.0
    in_rate, out_rate = rates
    return (prompt_tokens * in_rate + completion_tokens * out_rate) / 1_000_000.0


class GeminiProvider(LLMProvider):
    def __init__(
        self,
        api_key: str | None = None,
        model_id: str | None = None,
        api_base: str = _GEMINI_API_BASE,
        timeout_seconds: float = 60.0,
    ) -> None:
        self.provider_name = "gemini"
        env_model = os.environ.get("GEMINI_MODEL", "").strip()
        self.model_name = (model_id or env_model or settings.GEMINI_MODEL).strip()
        if api_key is None:
            raw_key = os.environ.get("GEMINI_API_KEY", settings.GEMINI_API_KEY)
        else:
            raw_key = api_key
        self.api_key = (raw_key or "").strip()
        self._api_base = api_base.rstrip("/")
        self._timeout_seconds = timeout_seconds

    def _require_api_key(self) -> str:
        if not self.api_key:
            raise RuntimeError("GEMINI_API_KEY is missing or empty")
        return self.api_key

    async def _post_generate_content(
        self,
        *,
        prompt: str,
        system_prompt: str | None,
        temperature: float,
        max_tokens: int,
        json_mode: bool = False,
    ) -> LLMResponse:
        api_key = self._require_api_key()
        t0 = time.perf_counter()

        generation_config: dict[str, Any] = {
            "temperature": float(temperature),
            "maxOutputTokens": int(max_tokens),
        }
        if json_mode:
            generation_config["responseMimeType"] = "application/json"

        payload: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": generation_config,
        }
        if system_prompt:
            payload["systemInstruction"] = {"parts": [{"text": system_prompt}]}

        url = f"{self._api_base}/{self.model_name}:generateContent"
        headers = {
            "x-goog-api-key": api_key,
            "Content-Type": "application/json",
        }

        async with httpx.AsyncClient(timeout=self._timeout_seconds) as client:
            resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()

        latency_ms = (time.perf_counter() - t0) * 1000.0
        candidates = data.get("candidates") or []
        if not candidates:
            raise RuntimeError("Gemini API returned empty candidates")

        parts = (candidates[0].get("content") or {}).get("parts") or []
        text = "".join(str(part.get("text") or "") for part in parts).strip()

        usage = data.get("usageMetadata") or {}
        prompt_tokens = int(usage.get("promptTokenCount") or 0)
        completion_tokens = int(usage.get("candidatesTokenCount") or 0)
        total_tokens = int(usage.get("totalTokenCount") or (prompt_tokens + completion_tokens))

        return LLMResponse(
            text=text,
            model=self.model_name,
            provider=self.provider_name,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            latency_ms=latency_ms,
            estimated_cost_usd=_estimate_gemini_cost(self.model_name, prompt_tokens, completion_tokens),
        )

    async def generate(
        self,
        prompt: str,
        system_prompt: str | None = None,
        temperature: float = 0.0,
        max_tokens: int = 256,
    ) -> LLMResponse:
        return await self._post_generate_content(
            prompt=prompt,
            system_prompt=system_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
            json_mode=False,
        )

    async def generate_json(
        self,
        prompt: str,
        schema: type[SchemaT],
        system_prompt: str | None = None,
        temperature: float = 0.0,
        max_tokens: int = 256,
    ) -> tuple[SchemaT, LLMResponse]:
        schema_json = json.dumps(schema.model_json_schema(), ensure_ascii=False)
        json_system = (
            f"{system_prompt.strip()}\n\n" if system_prompt else ""
        ) + (
            "You MUST respond with a single valid JSON object matching this JSON Schema. "
            "Output raw JSON only with no markdown fences or extra commentary.\n"
            f"JSON Schema: {schema_json}"
        )

        first_resp = await self._post_generate_content(
            prompt=prompt,
            system_prompt=json_system,
            temperature=temperature,
            max_tokens=max_tokens,
            json_mode=True,
        )

        try:
            json_str = _extract_json_object(first_resp.text)
            parsed = json.loads(json_str)
            validated = schema.model_validate(parsed)
            return validated, first_resp
        except (ValueError, json.JSONDecodeError, ValidationError) as first_exc:
            repair_prompt = (
                "Your previous response was not valid JSON matching the required schema.\n"
                f"Validation/Parse error: {first_exc}\n"
                f"Previous output:\n{first_resp.text}\n\n"
                f"Original request:\n{prompt}\n\n"
                "Return ONLY a single corrected valid JSON object matching the schema."
            )
            retry_resp = await self._post_generate_content(
                prompt=repair_prompt,
                system_prompt=json_system,
                temperature=0.0,
                max_tokens=max_tokens,
                json_mode=True,
            )
            combined_resp = LLMResponse(
                text=retry_resp.text,
                model=retry_resp.model,
                provider=retry_resp.provider,
                prompt_tokens=first_resp.prompt_tokens + retry_resp.prompt_tokens,
                completion_tokens=first_resp.completion_tokens + retry_resp.completion_tokens,
                total_tokens=first_resp.total_tokens + retry_resp.total_tokens,
                latency_ms=first_resp.latency_ms + retry_resp.latency_ms,
                estimated_cost_usd=first_resp.estimated_cost_usd + retry_resp.estimated_cost_usd,
            )
            try:
                json_str = _extract_json_object(retry_resp.text)
                parsed = json.loads(json_str)
                validated = schema.model_validate(parsed)
                return validated, combined_resp
            except (ValueError, json.JSONDecodeError, ValidationError) as retry_exc:
                raise ValueError(
                    f"Gemini failed to produce valid {schema.__name__} JSON after retry: {retry_exc}"
                ) from retry_exc
