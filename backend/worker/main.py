import asyncio
import logging
import signal
from typing import Any
from uuid import UUID

import redis.asyncio as aioredis
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.config import settings
from backend.app.db.models_rag import Document, DocumentChunk
from backend.app.db.session import AsyncSessionLocal, engine
from backend.app.services.embeddings import embed_texts
from backend.app.services.ingestion import chunk_text, extract_text
from backend.app.services.queue import dequeue_ingestion_job, get_redis_client

logger = logging.getLogger("supportpilot.worker")


async def process_job(
    job_payload: dict[str, Any],
    *,
    session_factory: async_sessionmaker[AsyncSession] = AsyncSessionLocal,
) -> bool:
    try:
        doc_id = UUID(str(job_payload["document_id"]))
        org_id = UUID(str(job_payload["organization_id"]))
    except (KeyError, ValueError, TypeError) as exc:
        logger.error("Invalid ingestion job payload %s: %s", job_payload, exc)
        return False

    async with session_factory() as db:
        result = await db.execute(
            select(Document).where(
                Document.id == doc_id,
                Document.organization_id == org_id,
            )
        )
        doc = result.scalar_one_or_none()
        if doc is None:
            logger.info("Document %s not found (likely deleted before processing); skipping.", doc_id)
            return False

        doc.status = "processing"
        doc.error_message = None
        await db.commit()

        try:
            storage_path = str(job_payload.get("storage_path") or doc.storage_path)
            file_type = str(job_payload.get("file_type") or doc.file_type)

            extracted_text = await asyncio.to_thread(extract_text, storage_path, file_type)
            chunks = chunk_text(extracted_text)
            if not chunks:
                raise ValueError("Document produced zero non-empty text chunks")

            vectors = await embed_texts(chunks)
            if len(vectors) != len(chunks):
                raise RuntimeError("Embedding count mismatch")

            await db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == doc.id))

            for idx, (chunk_content, vector) in enumerate(zip(chunks, vectors)):
                db.add(
                    DocumentChunk(
                        organization_id=doc.organization_id,
                        document_id=doc.id,
                        chunk_index=idx,
                        content=chunk_content,
                        metadata_json={
                            "filename": doc.filename,
                            "file_type": doc.file_type,
                            "chunk_index": idx,
                        },
                        embedding=vector,
                        search_vector=func_to_tsvector(chunk_content),
                    )
                )

            doc.status = "completed"
            doc.chunk_count = len(chunks)
            doc.error_message = None
            await db.commit()
            logger.info("Processed document %s (%d chunks)", doc.id, len(chunks))
            return True

        except Exception as exc:
            logger.exception("Failed processing document %s: %s", doc_id, exc)
            await db.rollback()
            await db.execute(
                update(Document)
                .where(Document.id == doc_id, Document.organization_id == org_id)
                .values(status="failed", error_message=str(exc)[:2000])
            )
            await db.commit()
            return False


def func_to_tsvector(text: str) -> Any:
    from sqlalchemy import func

    return func.to_tsvector("english", text)


async def run_once(
    redis_client: aioredis.Redis,
    *,
    session_factory: async_sessionmaker[AsyncSession] = AsyncSessionLocal,
    timeout: int = 5,
    queue_key: str | None = None,
) -> bool:
    job = await dequeue_ingestion_job(redis_client, timeout=timeout, queue_key=queue_key)
    if job is None:
        return False
    return await process_job(job, session_factory=session_factory)


async def run_worker() -> None:
    logging.basicConfig(
        level=getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()

    def _request_shutdown() -> None:
        logger.info("Shutdown signal received; stopping ingestion worker...")
        stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _request_shutdown)
        except NotImplementedError:
            signal.signal(sig, lambda *_: _request_shutdown())

    redis_client = get_redis_client()
    logger.info("Ingestion worker listening on queue '%s'", settings.INGESTION_QUEUE_KEY)
    try:
        while not stop_event.is_set():
            try:
                await run_once(redis_client, timeout=5)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.exception("Unexpected worker loop error: %s", exc)
                await asyncio.sleep(1.0)
    finally:
        await redis_client.aclose()
        await engine.dispose()
        logger.info("Ingestion worker stopped cleanly.")


if __name__ == "__main__":
    asyncio.run(run_worker())
