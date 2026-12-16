import asyncio
import copy
import os
import selectors
import sys
import threading
import weakref
from collections.abc import AsyncIterator, Collection, Iterator, Mapping, Sequence
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    DeltaChannelHistory,
)
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from backend.app.config import settings


def normalize_pg_dsn(database_url: str) -> str:
    dsn = (database_url or "").strip()
    if dsn.startswith("postgresql+asyncpg://"):
        return "postgresql://" + dsn[len("postgresql+asyncpg://") :]
    if dsn.startswith("postgresql+psycopg://"):
        return "postgresql://" + dsn[len("postgresql+psycopg://") :]
    if dsn.startswith("postgres://"):
        return "postgresql://" + dsn[len("postgres://") :]
    return dsn


class _LoopBridgedPostgresSaver(BaseCheckpointSaver[Any]):
    """Bridges AsyncPostgresSaver onto a dedicated SelectorEventLoop on Windows ProactorEventLoop."""

    def __init__(
        self,
        inner: AsyncPostgresSaver,
        selector_loop: asyncio.AbstractEventLoop,
    ) -> None:
        super().__init__(serde=inner.serde)
        self._inner = inner
        self._selector_loop = selector_loop

    def _run_on_selector(self, coro: Any) -> Any:
        future = asyncio.run_coroutine_threadsafe(coro, self._selector_loop)
        return asyncio.wrap_future(future)

    def _run_sync_on_selector(self, coro: Any) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self._selector_loop).result()

    async def setup(self) -> None:
        await self._run_on_selector(self._inner.setup())

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        return await self._run_on_selector(self._inner.aget_tuple(config))

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        async def _collect() -> list[CheckpointTuple]:
            items: list[CheckpointTuple] = []
            async for item in self._inner.alist(config, filter=filter, before=before, limit=limit):
                items.append(item)
            return items

        items = await self._run_on_selector(_collect())
        for item in items:
            yield item

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        return await self._run_on_selector(
            self._inner.aput(config, checkpoint, metadata, new_versions)
        )

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        await self._run_on_selector(
            self._inner.aput_writes(config, writes, task_id, task_path)
        )

    async def adelete_thread(self, thread_id: str) -> None:
        await self._run_on_selector(self._inner.adelete_thread(thread_id))

    async def aprune(
        self,
        thread_ids: Sequence[str],
        *,
        strategy: str = "keep_latest",
    ) -> None:
        await self._run_on_selector(self._inner.aprune(thread_ids, strategy=strategy))

    async def aget_delta_channel_history(
        self,
        *,
        config: RunnableConfig,
        channels: Sequence[str],
    ) -> Mapping[str, DeltaChannelHistory]:
        return await self._run_on_selector(
            self._inner.aget_delta_channel_history(config=config, channels=channels)
        )

    def get_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        return self._run_sync_on_selector(self._inner.aget_tuple(config))

    def list(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> Iterator[CheckpointTuple]:
        async def _collect() -> list[CheckpointTuple]:
            items: list[CheckpointTuple] = []
            async for item in self._inner.alist(config, filter=filter, before=before, limit=limit):
                items.append(item)
            return items

        return iter(self._run_sync_on_selector(_collect()))

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        return self._run_sync_on_selector(
            self._inner.aput(config, checkpoint, metadata, new_versions)
        )

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        self._run_sync_on_selector(
            self._inner.aput_writes(config, writes, task_id, task_path)
        )

    def delete_thread(self, thread_id: str) -> None:
        self._run_sync_on_selector(self._inner.adelete_thread(thread_id))

    def get_next_version(self, current: Any, channel: None) -> Any:
        return self._inner.get_next_version(current, channel)

    def with_allowlist(
        self, extra_allowlist: Collection[tuple[str, ...]]
    ) -> "_LoopBridgedPostgresSaver":
        cloned_inner = self._inner.with_allowlist(extra_allowlist)
        if cloned_inner is self._inner:
            return self
        clone = copy.copy(self)
        clone._inner = cloned_inner
        clone.serde = cloned_inner.serde
        return clone


# Direct loop-scoped cache for non-Proactor loops (Linux, macOS, Docker, Windows SelectorEventLoop)
_loop_checkpointers: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[str, tuple[AsyncConnectionPool, AsyncPostgresSaver]]
] = weakref.WeakKeyDictionary()
_loop_locks: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = weakref.WeakKeyDictionary()

# Dedicated SelectorEventLoop thread for Windows ProactorEventLoop hosts
_selector_thread: threading.Thread | None = None
_selector_loop: asyncio.AbstractEventLoop | None = None
_selector_init_lock = threading.Lock()
_bridged_checkpointers: dict[str, tuple[AsyncConnectionPool, _LoopBridgedPostgresSaver]] = {}


def _get_loop_lock(loop: asyncio.AbstractEventLoop) -> asyncio.Lock:
    lock = _loop_locks.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _loop_locks[loop] = lock
    return lock


def _ensure_selector_loop() -> asyncio.AbstractEventLoop:
    global _selector_thread, _selector_loop
    with _selector_init_lock:
        if _selector_loop is not None and not _selector_loop.is_closed():
            return _selector_loop

        ready = threading.Event()
        holder: dict[str, asyncio.AbstractEventLoop] = {}

        def _runner() -> None:
            loop = asyncio.SelectorEventLoop(selectors.SelectSelector())
            asyncio.set_event_loop(loop)
            holder["loop"] = loop
            ready.set()
            loop.run_forever()

        _selector_thread = threading.Thread(
            target=_runner,
            name="supportpilot-pg-selector-loop",
            daemon=True,
        )
        _selector_thread.start()
        ready.wait()
        _selector_loop = holder["loop"]
        return _selector_loop


def _is_windows_proactor_loop(loop: asyncio.AbstractEventLoop) -> bool:
    if sys.platform != "win32":
        return False
    proactor_cls = getattr(asyncio, "ProactorEventLoop", None)
    return proactor_cls is not None and isinstance(loop, proactor_cls)


async def _create_pool_and_saver(dsn: str) -> tuple[AsyncConnectionPool, AsyncPostgresSaver]:
    pool = AsyncConnectionPool(
        conninfo=dsn,
        min_size=1,
        max_size=10,
        open=False,
        kwargs={
            "autocommit": True,
            "prepare_threshold": 0,
            "row_factory": dict_row,
        },
    )
    await pool.open(wait=True)
    saver = AsyncPostgresSaver(pool)
    await saver.setup()
    return pool, saver


async def get_checkpointer(database_url: str | None = None) -> BaseCheckpointSaver[Any]:
    raw_url = database_url or os.getenv("DATABASE_URL") or settings.DATABASE_URL
    dsn = normalize_pg_dsn(raw_url)
    running_loop = asyncio.get_running_loop()

    if _is_windows_proactor_loop(running_loop):
        if dsn in _bridged_checkpointers:
            return _bridged_checkpointers[dsn][1]

        async with _get_loop_lock(running_loop):
            if dsn in _bridged_checkpointers:
                return _bridged_checkpointers[dsn][1]
            selector_loop = _ensure_selector_loop()
            pool, inner = await asyncio.wrap_future(
                asyncio.run_coroutine_threadsafe(_create_pool_and_saver(dsn), selector_loop)
            )
            bridged = _LoopBridgedPostgresSaver(inner=inner, selector_loop=selector_loop)
            _bridged_checkpointers[dsn] = (pool, bridged)
            return bridged

    per_loop = _loop_checkpointers.get(running_loop)
    if per_loop is not None and dsn in per_loop:
        return per_loop[dsn][1]

    async with _get_loop_lock(running_loop):
        per_loop = _loop_checkpointers.get(running_loop)
        if per_loop is None:
            per_loop = {}
            _loop_checkpointers[running_loop] = per_loop
        if dsn in per_loop:
            return per_loop[dsn][1]

        pool, saver = await _create_pool_and_saver(dsn)
        per_loop[dsn] = (pool, saver)
        return saver


async def close_checkpointers() -> None:
    running_loop = asyncio.get_running_loop()
    per_loop = _loop_checkpointers.pop(running_loop, None)
    if per_loop:
        for pool, _ in per_loop.values():
            await pool.close()

    if _bridged_checkpointers and _selector_loop is not None and not _selector_loop.is_closed():
        pools = [pool for pool, _ in _bridged_checkpointers.values()]
        _bridged_checkpointers.clear()

        async def _close_bridged() -> None:
            for pool in pools:
                await pool.close()

        await asyncio.wrap_future(
            asyncio.run_coroutine_threadsafe(_close_bridged(), _selector_loop)
        )
