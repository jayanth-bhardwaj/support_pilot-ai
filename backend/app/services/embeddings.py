import asyncio
import threading
import weakref
from typing import Any

from sentence_transformers import SentenceTransformer

from backend.app.config import settings

_model_instance: SentenceTransformer | None = None
_model_id_loaded: str | None = None
_model_thread_lock = threading.Lock()
_loop_locks: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = weakref.WeakKeyDictionary()


def _get_async_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _loop_locks.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _loop_locks[loop] = lock
    return lock


def _load_embedding_model_sync(model_id: str) -> SentenceTransformer:
    global _model_instance, _model_id_loaded
    with _model_thread_lock:
        if _model_instance is None or _model_id_loaded != model_id:
            _model_instance = SentenceTransformer(model_id)
            _model_id_loaded = model_id
        return _model_instance


async def get_embedding_model() -> SentenceTransformer:
    model_id = settings.EMBEDDING_MODEL_ID
    if _model_instance is not None and _model_id_loaded == model_id:
        return _model_instance
    async with _get_async_lock():
        if _model_instance is not None and _model_id_loaded == model_id:
            return _model_instance
        return await asyncio.to_thread(_load_embedding_model_sync, model_id)


def _encode_sync(model: SentenceTransformer, texts: list[str]) -> list[list[float]]:
    vectors: Any = model.encode(
        texts,
        normalize_embeddings=True,
        convert_to_numpy=True,
        show_progress_bar=False,
    )
    return [[float(val) for val in row] for row in vectors]


async def embed_texts(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    model = await get_embedding_model()
    return await asyncio.to_thread(_encode_sync, model, texts)


async def embed_query(text: str) -> list[float]:
    vectors = await embed_texts([text])
    return vectors[0]
