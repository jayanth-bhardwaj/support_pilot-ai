import json
from typing import Any
from uuid import UUID, uuid4

import redis.asyncio as aioredis

from backend.app.config import settings


def get_redis_client(
    redis_url: str | None = None,
    *,
    socket_timeout: float | None = 15.0,
    socket_connect_timeout: float | None = 5.0,
) -> aioredis.Redis:
    return aioredis.from_url(
        redis_url or settings.REDIS_URL,
        decode_responses=True,
        socket_timeout=socket_timeout,
        socket_connect_timeout=socket_connect_timeout,
    )


def build_ingestion_job_payload(
    *,
    document_id: UUID,
    organization_id: UUID,
    storage_path: str,
    filename: str,
    file_type: str,
    attempt: int = 1,
    job_id: UUID | None = None,
) -> dict[str, Any]:
    return {
        "job_id": str(job_id or uuid4()),
        "document_id": str(document_id),
        "organization_id": str(organization_id),
        "storage_path": storage_path,
        "filename": filename,
        "file_type": file_type,
        "attempt": attempt,
    }


async def enqueue_ingestion_job(
    payload: dict[str, Any],
    *,
    redis_client: aioredis.Redis | None = None,
    queue_key: str | None = None,
) -> int:
    key = queue_key or settings.INGESTION_QUEUE_KEY
    raw_payload = json.dumps(payload)
    owns_client = redis_client is None
    client = redis_client or get_redis_client()
    try:
        return int(await client.rpush(key, raw_payload))
    finally:
        if owns_client:
            await client.aclose()


async def dequeue_ingestion_job(
    redis_client: aioredis.Redis,
    *,
    timeout: int = 5,
    queue_key: str | None = None,
) -> dict[str, Any] | None:
    key = queue_key or settings.INGESTION_QUEUE_KEY
    result = await redis_client.blpop([key], timeout=timeout)
    if result is None:
        return None
    _, raw_payload = result
    if isinstance(raw_payload, bytes):
        raw_payload = raw_payload.decode("utf-8")
    data = json.loads(raw_payload)
    if not isinstance(data, dict):
        raise ValueError("Ingestion job payload must be a JSON object")
    return data
