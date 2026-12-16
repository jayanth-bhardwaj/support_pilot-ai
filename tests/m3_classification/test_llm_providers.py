"""M3 black-box tests for LLMProvider factory env swapping and missing-key errors."""

from __future__ import annotations

import importlib
import inspect
from collections.abc import Callable
from typing import Any

import pytest


def _clear_settings_cache() -> None:
    try:
        config_mod = importlib.import_module("backend.app.config")
    except ImportError:
        return
    get_settings = getattr(config_mod, "get_settings", None)
    if callable(get_settings) and hasattr(get_settings, "cache_clear"):
        get_settings.cache_clear()


def _resolve_factory_callable() -> Callable[..., Any]:
    factory_mod = importlib.import_module("backend.app.services.llm.factory")
    preferred_names = (
        "get_llm_provider",
        "create_llm_provider",
        "build_llm_provider",
        "make_llm_provider",
        "get_provider",
    )
    for name in preferred_names:
        fn = getattr(factory_mod, name, None)
        if callable(fn):
            return fn

    for _, obj in inspect.getmembers(factory_mod, inspect.isfunction):
        if obj.__module__ == factory_mod.__name__ and not obj.__name__.startswith("_"):
            return obj

    raise AssertionError("No public LLMProvider factory callable found in backend.app.services.llm.factory")


def test_factory_returns_hf_local_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    """LLM_PROVIDER=hf returns an HFLocalProvider instance."""
    from backend.app.services.llm.base import LLMProvider
    from backend.app.services.llm.hf_local import HFLocalProvider

    monkeypatch.setenv("LLM_PROVIDER", "hf")
    _clear_settings_cache()
    factory_fn = _resolve_factory_callable()

    provider = factory_fn()
    assert isinstance(provider, LLMProvider)
    assert isinstance(provider, HFLocalProvider)


@pytest.mark.asyncio(loop_scope="session")
async def test_factory_openai_missing_key_raises_and_dummy_key_returns_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """LLM_PROVIDER=openai raises explicit error without key and returns OpenAIProvider with key."""
    from backend.app.services.llm.base import LLMProvider
    from backend.app.services.llm.openai_provider import OpenAIProvider

    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    _clear_settings_cache()
    factory_fn = _resolve_factory_callable()

    with pytest.raises((RuntimeError, ValueError)):
        provider = factory_fn()
        await provider.generate("test prompt without api key")

    monkeypatch.setenv("OPENAI_API_KEY", "sk-dummy-test-key-1234567890")
    _clear_settings_cache()
    provider_with_key = factory_fn()
    assert isinstance(provider_with_key, LLMProvider)
    assert isinstance(provider_with_key, OpenAIProvider)


@pytest.mark.asyncio(loop_scope="session")
async def test_factory_gemini_missing_key_raises_and_dummy_key_returns_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """LLM_PROVIDER=gemini raises explicit error without key and returns GeminiProvider with key."""
    from backend.app.services.llm.base import LLMProvider
    from backend.app.services.llm.gemini_provider import GeminiProvider

    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    _clear_settings_cache()
    factory_fn = _resolve_factory_callable()

    with pytest.raises((RuntimeError, ValueError)):
        provider = factory_fn()
        await provider.generate("test prompt without api key")

    monkeypatch.setenv("GEMINI_API_KEY", "AIza-dummy-test-key-1234567890")
    _clear_settings_cache()
    provider_with_key = factory_fn()
    assert isinstance(provider_with_key, LLMProvider)
    assert isinstance(provider_with_key, GeminiProvider)


def test_factory_invalid_provider_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """Invalid LLM_PROVIDER raises an explicit RuntimeError or ValueError."""
    monkeypatch.setenv("LLM_PROVIDER", "invalid_unknown_provider")
    _clear_settings_cache()
    factory_fn = _resolve_factory_callable()

    with pytest.raises((RuntimeError, ValueError)):
        factory_fn()
