"""Shared test fixtures for SupportPilot AI black-box acceptance suites.

Uses real PostgreSQL (pgvector) and real Redis exclusively—zero SQLite, zero fakeredis,
and zero in-memory DB/broker substitutes.
"""

from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import AsyncIterator, Callable, Coroutine
from pathlib import Path
from typing import Any

import asyncpg
import httpx
import psycopg
import pytest
import pytest_asyncio
import redis.asyncio as aioredis
from sqlalchemy.engine.url import make_url

REPO_ROOT = Path(__file__).resolve().parent.parent

# Configure workspace-local Hugging Face cache if present without breaking CI.
_LOCAL_HF_CACHE = REPO_ROOT / ".hf_cache"
if _LOCAL_HF_CACHE.is_dir():
    os.environ.setdefault("HF_HOME", str(_LOCAL_HF_CACHE))
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

DEFAULT_TEST_DATABASE_URL = (
    "postgresql+asyncpg://supportpilot:supportpilot@127.0.0.1:5432/supportpilot_test"
)
DEFAULT_REDIS_URL = "redis://127.0.0.1:6379/0"

TEST_DATABASE_URL = (
    os.environ.get("TEST_DATABASE_URL")
    or os.environ.get("DATABASE_URL")
    or DEFAULT_TEST_DATABASE_URL
)
TEST_REDIS_URL = (
    os.environ.get("TEST_REDIS_URL")
    or os.environ.get("REDIS_URL")
    or DEFAULT_REDIS_URL
)

# Export before importing the FastAPI app so Settings binds to the test services.
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["REDIS_URL"] = TEST_REDIS_URL
os.environ.setdefault("INGESTION_QUEUE_KEY", "supportpilot:ingestion_queue")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret-key-min-32-chars-for-jwt-hs256")
os.environ.setdefault("JWT_ALGORITHM", "HS256")


def _to_psycopg_dsn(url_str: str, database: str | None = None) -> str:
    url = make_url(url_str).set(drivername="postgresql")
    if database is not None:
        url = url.set(database=database)
    return url.render_as_string(hide_password=False)


def _to_asyncpg_dsn(url_str: str) -> str:
    url = make_url(url_str).set(drivername="postgresql")
    return url.render_as_string(hide_password=False)


def _ensure_database_exists_and_vector_extension(db_url: str) -> None:
    parsed = make_url(db_url)
    target_db = parsed.database
    if not target_db or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", target_db):
        raise ValueError(f"Unsafe or missing database name in TEST_DATABASE_URL: {target_db!r}")

    target_dsn = _to_psycopg_dsn(db_url)
    connected = False
    try:
        with psycopg.connect(target_dsn, autocommit=True):
            connected = True
    except psycopg.OperationalError:
        connected = False

    if not connected:
        last_err: Exception | None = None
        for maint_db in ("postgres", "supportpilot"):
            if maint_db == target_db:
                continue
            maint_dsn = _to_psycopg_dsn(db_url, database=maint_db)
            try:
                with psycopg.connect(maint_dsn, autocommit=True) as conn:
                    with conn.cursor() as cur:
                        cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (target_db,))
                        if cur.fetchone() is None:
                            cur.execute(f'CREATE DATABASE "{target_db}"')
                last_err = None
                break
            except psycopg.OperationalError as exc:
                last_err = exc
        if last_err is not None:
            raise RuntimeError(
                f"Could not connect to PostgreSQL maintenance DB to create {target_db!r}: {last_err}"
            ) from last_err

    with psycopg.connect(target_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("CREATE EXTENSION IF NOT EXISTS vector;")


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return REPO_ROOT


@pytest.fixture(scope="session")
def test_database_url() -> str:
    return TEST_DATABASE_URL


@pytest.fixture(scope="session")
def test_redis_url() -> str:
    return TEST_REDIS_URL


@pytest.fixture(scope="session")
def ensure_test_db_and_migrations() -> None:
    """Create the test database if absent, enable pgvector, and run Alembic upgrade head."""
    _ensure_database_exists_and_vector_extension(TEST_DATABASE_URL)

    env = os.environ.copy()
    env["DATABASE_URL"] = TEST_DATABASE_URL
    env["REDIS_URL"] = TEST_REDIS_URL

    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            "Alembic upgrade head failed:\n"
            f"STDOUT:\n{result.stdout}\n"
            f"STDERR:\n{result.stderr}"
        )


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def redis_client(
    ensure_test_db_and_migrations: None,
) -> AsyncIterator[aioredis.Redis]:
    client = aioredis.from_url(TEST_REDIS_URL, decode_responses=True)
    try:
        yield client
    finally:
        await client.aclose()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def client(
    ensure_test_db_and_migrations: None,
) -> AsyncIterator[httpx.AsyncClient]:
    from backend.app.main import app

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
            yield ac


@pytest_asyncio.fixture(scope="function", loop_scope="session")
async def db_conn(
    ensure_test_db_and_migrations: None,
) -> AsyncIterator[asyncpg.Connection]:
    conn = await asyncpg.connect(_to_asyncpg_dsn(TEST_DATABASE_URL))
    try:
        yield conn
    finally:
        await conn.close()


_SERVICE_FIXTURES = frozenset(
    {
        "client",
        "db_conn",
        "redis_client",
        "drain_ingestion_queue",
        "register_org",
        "register_user",
        "create_user_as_admin",
        "login_user",
        "ensure_test_db_and_migrations",
    }
)


@pytest_asyncio.fixture(autouse=True, scope="function", loop_scope="session")
async def clean_state(request: pytest.FixtureRequest) -> AsyncIterator[None]:
    """Truncate public tables and flush test Redis before tests that use live services."""
    if not _SERVICE_FIXTURES.intersection(request.fixturenames):
        yield
        return

    request.getfixturevalue("ensure_test_db_and_migrations")

    conn = await asyncpg.connect(_to_asyncpg_dsn(TEST_DATABASE_URL))
    try:
        rows = await conn.fetch(
            """
            SELECT tablename
            FROM pg_tables
            WHERE schemaname = 'public'
              AND tablename NOT IN ('alembic_version', 'checkpoint_migrations')
            ORDER BY tablename
            """
        )
        if rows:
            quoted_tables = ", ".join(f'"{row["tablename"]}"' for row in rows)
            await conn.execute(f"TRUNCATE TABLE {quoted_tables} RESTART IDENTITY CASCADE")
    finally:
        await conn.close()

    r = aioredis.from_url(TEST_REDIS_URL, decode_responses=True)
    try:
        await r.flushdb()
    finally:
        await r.aclose()
    yield


def auth_headers(token: str) -> dict[str, str]:
    """Build Authorization Bearer header dict."""
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def register_org(
    client: httpx.AsyncClient,
) -> Callable[[str, str, str, str, str], Coroutine[Any, Any, dict[str, Any]]]:
    async def _register_org(
        name: str,
        slug: str,
        admin_email: str,
        admin_password: str = "StrongPass123!",
        admin_full_name: str = "Org Admin",
    ) -> dict[str, Any]:
        resp = await client.post(
            "/api/v1/auth/register-org",
            json={
                "organization_name": name,
                "organization_slug": slug,
                "admin_email": admin_email,
                "admin_password": admin_password,
                "admin_full_name": admin_full_name,
            },
        )
        assert resp.status_code == 201, f"Expected 201, got {resp.status_code}: {resp.text}"
        return resp.json()

    return _register_org


@pytest.fixture
def register_user(
    client: httpx.AsyncClient,
) -> Callable[..., Coroutine[Any, Any, httpx.Response]]:
    async def _register_user(
        organization_slug: str,
        email: str,
        password: str = "CustomerPass123!",
        full_name: str = "Test Customer",
        role: str | None = None,
    ) -> httpx.Response:
        payload: dict[str, Any] = {
            "organization_slug": organization_slug,
            "email": email,
            "password": password,
            "full_name": full_name,
        }
        if role is not None:
            payload["role"] = role
        return await client.post("/api/v1/auth/register", json=payload)

    return _register_user


@pytest.fixture
def create_user_as_admin(
    client: httpx.AsyncClient,
) -> Callable[..., Coroutine[Any, Any, httpx.Response]]:
    async def _create_user(
        admin_token: str,
        email: str,
        password: str = "MemberPass123!",
        full_name: str = "Org Member",
        role: str = "agent",
    ) -> httpx.Response:
        return await client.post(
            "/api/v1/auth/users",
            headers=auth_headers(admin_token),
            json={
                "email": email,
                "password": password,
                "full_name": full_name,
                "role": role,
            },
        )

    return _create_user


@pytest.fixture
def login_user(
    client: httpx.AsyncClient,
) -> Callable[..., Coroutine[Any, Any, httpx.Response]]:
    async def _login(
        email: str,
        password: str,
        organization_slug: str | None = None,
    ) -> httpx.Response:
        payload: dict[str, Any] = {"email": email, "password": password}
        if organization_slug is not None:
            payload["organization_slug"] = organization_slug
        return await client.post("/api/v1/auth/login", json=payload)

    return _login


@pytest.fixture
def drain_ingestion_queue(
    repo_root: Path,
    test_database_url: str,
    test_redis_url: str,
    redis_client: aioredis.Redis,
) -> Callable[..., Coroutine[Any, Any, None]]:
    """Run the real Redis/PostgreSQL ingestion worker subprocess until queued docs finish."""

    async def _drain(document_ids: list[str], timeout_s: float = 120.0) -> None:
        env = os.environ.copy()
        env["DATABASE_URL"] = test_database_url
        env["REDIS_URL"] = test_redis_url
        env.setdefault("PYTHONUNBUFFERED", "1")
        queue_key = env.get("INGESTION_QUEUE_KEY", "supportpilot:ingestion_queue")
        target_uuids = [uuid.UUID(doc_id) for doc_id in document_ids]

        with tempfile.TemporaryFile(mode="w+b") as log_file:
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "backend.worker.main",
                cwd=str(repo_root),
                env=env,
                stdout=log_file,
                stderr=subprocess.STDOUT,
            )
            conn = await asyncpg.connect(_to_asyncpg_dsn(test_database_url))
            try:
                deadline = time.monotonic() + timeout_s
                while time.monotonic() < deadline:
                    if proc.returncode is not None:
                        log_file.seek(0)
                        logs = log_file.read().decode("utf-8", errors="replace")
                        raise RuntimeError(
                            f"Worker exited prematurely (code {proc.returncode}):\n{logs}"
                        )

                    q_len = await redis_client.llen(queue_key)
                    if target_uuids:
                        rows = await conn.fetch(
                            "SELECT id, status FROM documents WHERE id = ANY($1::uuid[])",
                            target_uuids,
                        )
                        if (
                            q_len == 0
                            and len(rows) == len(target_uuids)
                            and all(r["status"] in ("completed", "failed") for r in rows)
                        ):
                            break
                    elif q_len == 0:
                        # Give worker a brief moment to finish any currently dequeued job
                        await asyncio.sleep(0.5)
                        break

                    await asyncio.sleep(0.25)
                else:
                    log_file.seek(0)
                    logs = log_file.read().decode("utf-8", errors="replace")
                    raise TimeoutError(
                        f"Timed out after {timeout_s}s waiting for worker to process {document_ids}.\n"
                        f"Worker logs:\n{logs}"
                    )

                assert proc.returncode is None, "Worker crashed before clean shutdown"
            finally:
                await conn.close()
                if proc.returncode is None:
                    proc.terminate()
                    try:
                        await asyncio.wait_for(proc.wait(), timeout=10.0)
                    except asyncio.TimeoutError:
                        proc.kill()
                        await proc.wait()

    return _drain
