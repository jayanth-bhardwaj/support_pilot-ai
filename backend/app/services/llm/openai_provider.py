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

_OPENAI_CHAT_COMPLETIONS_URL = "https://api.openai.com/v1/chat/completions"

# Approximate per-1M token pricing (USD) for cost estimation
_OPENAI_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1": (2.00, 8.00),
}


def _estimate_openai_cost(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    rates = _OPENAI_PRICING_PER_1M.get(model)
    if rates is None:
        return 0.0
    in_rate, out_rate = rates
    return (prompt_tokens * in_rate + completion_tokens * out_rate) / 1_000_000.0


class OpenAIProvider(LLMProvider):
    def __init__(
        self,
        api_key: str | None = None,
        model_id: str | None = None,
        base_url: str = _OPENAI_CHAT_COMPLETIONS_URL,
        timeout_seconds: float = 60.0,
    ) -> None:
        self.provider_name = "openai"
        env_model = os.environ.get("OPENAI_MODEL", "").strip()
        self.model_name = (model_id or env_model or settings.OPENAI_MODEL).strip()
        if api_key is None:
            raw_key = os.environ.get("OPENAI_API_KEY", settings.OPENAI_API_KEY)
        else:
            raw_key = api_key
        self.api_key = (raw_key or "").strip()
        self._base_url = base_url
        self._timeout_seconds = timeout_seconds

    def _require_api_key(self) -> str:
        if not self.api_key:
            raise RuntimeError("OPENAI_API_KEY is missing or empty")
        return self.api_key

    async def _post_completion(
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

        messages: list[dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        payload: dict[str, Any] = {
            "model": self.model_name,
            "messages": messages,
            "temperature": float(temperature),
            "max_tokens": int(max_tokens),
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        async with httpx.AsyncClient(timeout=self._timeout_seconds) as client:
            resp = await client.post(self._base_url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()

        latency_ms = (time.perf_counter() - t0) * 1000.0
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError("OpenAI API returned empty choices")
        message = choices[0].get("message") or {}
        text = str(message.get("content") or "").strip()

        usage = data.get("usage") or {}
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        total_tokens = int(usage.get("total_tokens") or (prompt_tokens + completion_tokens))
        model_used = str(data.get("model") or self.model_name)

        return LLMResponse(
            text=text,
            model=model_used,
            provider=self.provider_name,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            latency_ms=latency_ms,
            estimated_cost_usd=_estimate_openai_cost(model_used, prompt_tokens, completion_tokens),
        )

    async def generate(
        self,
        prompt: str,
        system_prompt: str | None = None,
        temperature: float = 0.0,
        max_tokens: int = 256,
    ) -> LLMResponse:
        return await self._post_completion(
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

        first_resp = await self._post_completion(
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
            retry_resp = await self._post_completion(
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
                    f"OpenAI failed to produce valid {schema.__name__} JSON after retry: {retry_exc}"
                ) from retry_exc
