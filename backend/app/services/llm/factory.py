import os

from backend.app.config import settings
from backend.app.services.llm.base import LLMProvider
from backend.app.services.llm.gemini_provider import GeminiProvider
from backend.app.services.llm.hf_local import HFLocalProvider, _resolve_device
from backend.app.services.llm.openai_provider import OpenAIProvider

_hf_provider: HFLocalProvider | None = None


def _get_env_or_setting(env_name: str, fallback: str) -> str:
    if env_name in os.environ:
        return os.environ[env_name].strip()
    return (fallback or "").strip()


def get_llm_provider() -> LLMProvider:
    global _hf_provider
    provider_name = (_get_env_or_setting("LLM_PROVIDER", settings.LLM_PROVIDER) or "hf").lower()

    if provider_name == "hf":
        hf_model_id = _get_env_or_setting("HF_MODEL_ID", settings.HF_MODEL_ID) or settings.HF_MODEL_ID
        hf_device = _get_env_or_setting("HF_DEVICE", settings.HF_DEVICE) or settings.HF_DEVICE
        resolved_device = _resolve_device(hf_device)
        if (
            _hf_provider is None
            or _hf_provider.model_name != hf_model_id
            or _hf_provider._device != resolved_device
        ):
            _hf_provider = HFLocalProvider(
                model_id=hf_model_id,
                device=hf_device,
            )
        return _hf_provider

    if provider_name == "openai":
        api_key = _get_env_or_setting("OPENAI_API_KEY", settings.OPENAI_API_KEY)
        if not api_key:
            raise ValueError("OPENAI_API_KEY must be configured when LLM_PROVIDER='openai'")
        model_id = _get_env_or_setting("OPENAI_MODEL", settings.OPENAI_MODEL) or settings.OPENAI_MODEL
        return OpenAIProvider(api_key=api_key, model_id=model_id)

    if provider_name == "gemini":
        api_key = _get_env_or_setting("GEMINI_API_KEY", settings.GEMINI_API_KEY)
        if not api_key:
            raise ValueError("GEMINI_API_KEY must be configured when LLM_PROVIDER='gemini'")
        model_id = _get_env_or_setting("GEMINI_MODEL", settings.GEMINI_MODEL) or settings.GEMINI_MODEL
        return GeminiProvider(api_key=api_key, model_id=model_id)

    raise ValueError(f"Unsupported LLM_PROVIDER: '{provider_name}'")
