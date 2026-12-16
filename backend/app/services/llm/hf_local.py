import asyncio
import json
import re
import threading
import time
import weakref
from typing import Any, TypeVar

import torch
from pydantic import BaseModel, ValidationError
from transformers import AutoModelForCausalLM, AutoTokenizer

from backend.app.config import settings
from backend.app.services.llm.base import LLMProvider, LLMResponse

SchemaT = TypeVar("SchemaT", bound=BaseModel)

_hf_cache: dict[tuple[str, str], tuple[Any, Any]] = {}
_hf_thread_lock = threading.Lock()
_loop_locks: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = weakref.WeakKeyDictionary()


def _get_async_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _loop_locks.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _loop_locks[loop] = lock
    return lock


def _resolve_device(requested_device: str) -> str:
    dev = (requested_device or "auto").strip().lower()
    if dev == "auto":
        return "cuda" if torch.cuda.is_available() else "cpu"
    return dev


def _load_hf_model_sync(model_id: str, device: str) -> tuple[Any, Any]:
    cache_key = (model_id, device)
    with _hf_thread_lock:
        if cache_key in _hf_cache:
            return _hf_cache[cache_key]

        tokenizer = AutoTokenizer.from_pretrained(model_id)
        dtype = torch.float16 if device.startswith("cuda") else torch.float32
        model = AutoModelForCausalLM.from_pretrained(model_id, dtype=dtype)
        model.to(device)
        model.eval()

        _hf_cache[cache_key] = (tokenizer, model)
        return tokenizer, model


def _strip_markdown_fences(raw_text: str) -> str:
    text = raw_text.strip()
    fence_match = re.match(r"^```(?:json)?\s*\n?(.*?)\n?```$", text, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        return fence_match.group(1).strip()
    if "```" in text:
        inner = re.search(r"```(?:json)?\s*\n?(.*?)\n?```", text, flags=re.DOTALL | re.IGNORECASE)
        if inner:
            return inner.group(1).strip()
    return text


def _extract_json_object(raw_text: str) -> str:
    cleaned = _strip_markdown_fences(raw_text)
    start = cleaned.find("{")
    if start == -1:
        raise ValueError("No JSON object found in LLM output")

    depth = 0
    in_string = False
    escape = False
    for idx in range(start, len(cleaned)):
        ch = cleaned[idx]
        if escape:
            escape = False
            continue
        if ch == "\\" and in_string:
            escape = True
            continue
        if ch == '"':
            in_string = not in_string
            continue
        if not in_string:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return cleaned[start : idx + 1]

    end = cleaned.rfind("}")
    if end > start:
        return cleaned[start : end + 1]
    raise ValueError("Unterminated JSON object in LLM output")


class HFLocalProvider(LLMProvider):
    def __init__(self, model_id: str | None = None, device: str | None = None) -> None:
        self.provider_name = "hf"
        self.model_name = model_id or settings.HF_MODEL_ID
        self._device = _resolve_device(device or settings.HF_DEVICE)

    async def _ensure_loaded(self) -> tuple[Any, Any]:
        cache_key = (self.model_name, self._device)
        if cache_key in _hf_cache:
            return _hf_cache[cache_key]
        async with _get_async_lock():
            if cache_key in _hf_cache:
                return _hf_cache[cache_key]
            return await asyncio.to_thread(_load_hf_model_sync, self.model_name, self._device)

    def _generate_sync(
        self,
        tokenizer: Any,
        model: Any,
        prompt: str,
        system_prompt: str | None,
        temperature: float,
        max_tokens: int,
    ) -> tuple[str, int, int, float]:
        t0 = time.perf_counter()

        messages: list[dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        if getattr(tokenizer, "chat_template", None):
            formatted_prompt = tokenizer.apply_chat_template(
                messages,
                tokenize=False,
                add_generation_prompt=True,
            )
        else:
            formatted_prompt = (f"{system_prompt}\n\n{prompt}" if system_prompt else prompt)

        inputs = tokenizer(formatted_prompt, return_tensors="pt")
        model_device = next(model.parameters()).device
        inputs = {k: v.to(model_device) for k, v in inputs.items()}
        prompt_tokens = int(inputs["input_ids"].shape[-1])

        pad_token_id = tokenizer.pad_token_id if tokenizer.pad_token_id is not None else tokenizer.eos_token_id
        gen_kwargs: dict[str, Any] = {
            "max_new_tokens": max_tokens,
            "pad_token_id": pad_token_id,
        }
        if temperature > 0.0:
            gen_kwargs["do_sample"] = True
            gen_kwargs["temperature"] = float(temperature)
        else:
            gen_kwargs["do_sample"] = False

        with torch.no_grad():
            output_ids = model.generate(**inputs, **gen_kwargs)

        generated_tokens = output_ids[0][prompt_tokens:]
        completion_tokens = int(generated_tokens.shape[-1])
        text = tokenizer.decode(generated_tokens, skip_special_tokens=True).strip()
        latency_ms = (time.perf_counter() - t0) * 1000.0
        return text, prompt_tokens, completion_tokens, latency_ms

    async def generate(
        self,
        prompt: str,
        system_prompt: str | None = None,
        temperature: float = 0.0,
        max_tokens: int = 256,
    ) -> LLMResponse:
        effective_max_tokens = max_tokens or settings.HF_MAX_NEW_TOKENS
        tokenizer, model = await self._ensure_loaded()
        text, prompt_tokens, completion_tokens, latency_ms = await asyncio.to_thread(
            self._generate_sync,
            tokenizer,
            model,
            prompt,
            system_prompt,
            temperature,
            effective_max_tokens,
        )
        return LLMResponse(
            text=text,
            model=self.model_name,
            provider=self.provider_name,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            latency_ms=latency_ms,
            estimated_cost_usd=0.0,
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

        first_resp = await self.generate(
            prompt=prompt,
            system_prompt=json_system,
            temperature=temperature,
            max_tokens=max_tokens,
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
            retry_resp = await self.generate(
                prompt=repair_prompt,
                system_prompt=json_system,
                temperature=0.0,
                max_tokens=max_tokens,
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
                    f"LLM failed to produce valid {schema.__name__} JSON after retry: {retry_exc}"
                ) from retry_exc
