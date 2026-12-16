import asyncio
import re
import threading
import time
import weakref
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sentence_transformers import CrossEncoder
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import settings
from backend.app.db.models_rag import Document, DocumentChunk, RagQueryLog
from backend.app.schemas.documents import CitationOut, RagQueryResponse
from backend.app.services.embeddings import embed_query
from backend.app.services.llm.factory import get_llm_provider
from backend.app.services.llm.usage import log_llm_usage

RRF_K = 60
NLI_ENTAILMENT_THRESHOLD = 0.35

_nli_model: CrossEncoder | None = None
_nli_model_id: str | None = None
_nli_thread_lock = threading.Lock()
_nli_loop_locks: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = weakref.WeakKeyDictionary()

RAG_SYSTEM_PROMPT = (
    "You are a factual support assistant. Use ONLY the Context below.\n"
    "If ANY source in the Context contains facts or steps that help answer the Question, respond with: "
    "ANSWER: <direct answer citing [Source N] with all exact numbers, steps, and details>\n"
    "Only if NONE of the Context relates to the Question, respond with: REFUSE: Not covered in the knowledge base."
)

DEFAULT_REFUSAL_MESSAGE = (
    "I cannot answer this question because the organization's knowledge base "
    "does not contain relevant information."
)

_REFUSAL_PHRASES = (
    "not covered in the knowledge base",
    "does not contain information",
    "does not contain sufficient",
    "does not provide information",
    "does not mention",
    "not mentioned in the provided",
    "not provided in the context",
    "context does not contain",
    "knowledge base does not contain",
    "knowledge base lacks",
    "cannot answer this question",
    "unable to answer this question",
    "no information available",
)


@dataclass
class _RetrievedChunk:
    chunk_id: UUID
    document_id: UUID
    filename: str
    chunk_index: int
    content: str
    cosine_similarity: float
    rrf_score: float = 0.0


async def retrieve_hybrid_chunks(
    db: AsyncSession,
    *,
    organization_id: UUID,
    query: str,
    top_k: int,
) -> list[_RetrievedChunk]:
    query_vec = await embed_query(query)
    candidate_limit = max(top_k * 4, 20)

    cosine_sim_expr = (1.0 - DocumentChunk.embedding.cosine_distance(query_vec)).label("cosine_similarity")
    vector_stmt = (
        select(
            DocumentChunk.id.label("chunk_id"),
            DocumentChunk.document_id.label("document_id"),
            Document.filename.label("filename"),
            DocumentChunk.chunk_index.label("chunk_index"),
            DocumentChunk.content.label("content"),
            cosine_sim_expr,
        )
        .join(Document, DocumentChunk.document_id == Document.id)
        .where(
            DocumentChunk.organization_id == organization_id,
            Document.organization_id == organization_id,
            Document.status == "completed",
        )
        .order_by(DocumentChunk.embedding.cosine_distance(query_vec).asc())
        .limit(candidate_limit)
    )
    vector_rows = (await db.execute(vector_stmt)).all()

    ts_query = func.plainto_tsquery("english", query)
    fts_rank_expr = func.ts_rank_cd(DocumentChunk.search_vector, ts_query).label("fts_rank")
    fts_stmt = (
        select(
            DocumentChunk.id.label("chunk_id"),
            DocumentChunk.document_id.label("document_id"),
            Document.filename.label("filename"),
            DocumentChunk.chunk_index.label("chunk_index"),
            DocumentChunk.content.label("content"),
            cosine_sim_expr,
            fts_rank_expr,
        )
        .join(Document, DocumentChunk.document_id == Document.id)
        .where(
            DocumentChunk.organization_id == organization_id,
            Document.organization_id == organization_id,
            Document.status == "completed",
            DocumentChunk.search_vector.op("@@")(ts_query),
        )
        .order_by(fts_rank_expr.desc())
        .limit(candidate_limit)
    )
    fts_rows = (await db.execute(fts_stmt)).all()

    candidates: dict[UUID, _RetrievedChunk] = {}

    for rank, row in enumerate(vector_rows, start=1):
        chunk = _RetrievedChunk(
            chunk_id=row.chunk_id,
            document_id=row.document_id,
            filename=row.filename,
            chunk_index=row.chunk_index,
            content=row.content,
            cosine_similarity=float(row.cosine_similarity),
            rrf_score=1.0 / (RRF_K + rank),
        )
        candidates[row.chunk_id] = chunk

    for rank, row in enumerate(fts_rows, start=1):
        rrf_contrib = 1.0 / (RRF_K + rank)
        existing = candidates.get(row.chunk_id)
        if existing is not None:
            existing.rrf_score += rrf_contrib
        else:
            candidates[row.chunk_id] = _RetrievedChunk(
                chunk_id=row.chunk_id,
                document_id=row.document_id,
                filename=row.filename,
                chunk_index=row.chunk_index,
                content=row.content,
                cosine_similarity=float(row.cosine_similarity),
                rrf_score=rrf_contrib,
            )

    ranked = sorted(
        candidates.values(),
        key=lambda c: (c.rrf_score, c.cosine_similarity),
        reverse=True,
    )
    return ranked[:top_k]


def _get_nli_async_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _nli_loop_locks.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _nli_loop_locks[loop] = lock
    return lock


def _load_nli_model_sync(model_id: str) -> CrossEncoder:
    global _nli_model, _nli_model_id
    with _nli_thread_lock:
        if _nli_model is None or _nli_model_id != model_id:
            _nli_model = CrossEncoder(model_id)
            _nli_model_id = model_id
        return _nli_model


async def get_nli_model() -> CrossEncoder:
    model_id = settings.NLI_MODEL_ID
    if _nli_model is not None and _nli_model_id == model_id:
        return _nli_model
    async with _get_nli_async_lock():
        if _nli_model is not None and _nli_model_id == model_id:
            return _nli_model
        return await asyncio.to_thread(_load_nli_model_sync, model_id)


def _split_spans(text: str, max_spans: int) -> list[str]:
    spans: list[str] = []
    seen: set[str] = set()
    cleaned_full = text.strip()
    if len(cleaned_full) >= 8:
        spans.append(cleaned_full)
        seen.add(cleaned_full)
    for part in re.split(r"(?<=[.!?])\s+|\n+", cleaned_full):
        candidate = part.strip()
        if len(candidate) < 8 or candidate in seen:
            continue
        if candidate.upper().startswith(("NOTICE:", "REFERENCE:")):
            continue
        spans.append(candidate)
        seen.add(candidate)
        if len(spans) >= max_spans:
            break
    return spans


def _score_nli_sync(model: CrossEncoder, pairs: list[tuple[str, str]]) -> list[tuple[float, float, float]]:
    raw_probs: Any = model.predict(pairs, apply_softmax=True, show_progress_bar=False)
    return [(float(row[0]), float(row[1]), float(row[2])) for row in raw_probs]


async def verify_answer_entailment(
    answer_text: str,
    focused_chunks: list[_RetrievedChunk],
) -> tuple[bool, float]:
    if not focused_chunks or not answer_text.strip():
        return False, 0.0

    premise_spans: list[str] = []
    seen_premises: set[str] = set()
    for chunk in focused_chunks:
        for span in _split_spans(chunk.content, max_spans=10):
            if span not in seen_premises:
                premise_spans.append(span)
                seen_premises.add(span)
            if len(premise_spans) >= 20:
                break
        if len(premise_spans) >= 20:
            break

    hypothesis_spans = _split_spans(answer_text, max_spans=6)
    if not premise_spans or not hypothesis_spans:
        return False, 0.0

    pairs = [(premise, hyp) for premise in premise_spans for hyp in hypothesis_spans]
    nli_model = await get_nli_model()
    scored = await asyncio.to_thread(_score_nli_sync, nli_model, pairs)
    # Label order for cross-encoder/nli-deberta-v3-small: 0=contradiction, 1=entailment, 2=neutral
    max_entailment = max(entailment for _, entailment, _ in scored)
    return max_entailment >= NLI_ENTAILMENT_THRESHOLD, max_entailment


def _select_focused_chunks(
    retrieved: list[_RetrievedChunk],
    top_score: float,
) -> list[_RetrievedChunk]:
    if not retrieved:
        return []
    sim_floor = max(settings.RAG_SIMILARITY_THRESHOLD * 0.75, top_score - 0.15)
    focused = [chunk for chunk in retrieved if chunk.cosine_similarity >= sim_floor]
    if not focused:
        focused = [max(retrieved, key=lambda c: c.cosine_similarity)]
    # Order by cosine similarity descending so [Source 1] is the strongest match for the LLM.
    return sorted(focused, key=lambda c: (c.cosine_similarity, c.rrf_score), reverse=True)


def _parse_grounded_response(raw_text: str) -> tuple[bool, str]:
    stripped = raw_text.strip()
    upper = stripped.upper()
    if upper.startswith("REFUSE:") or upper == "REFUSE":
        explanation = stripped.split(":", 1)[1].strip() if ":" in stripped else ""
        return True, explanation or DEFAULT_REFUSAL_MESSAGE

    if upper.startswith("ANSWER:"):
        answer_text = stripped.split(":", 1)[1].strip()
        if not answer_text:
            return True, DEFAULT_REFUSAL_MESSAGE
        lowered_ans = answer_text.lower()
        if any(phrase in lowered_ans for phrase in _REFUSAL_PHRASES):
            return True, answer_text
        return False, answer_text

    if not stripped:
        return True, DEFAULT_REFUSAL_MESSAGE

    lowered = stripped.lower()
    if any(phrase in lowered for phrase in _REFUSAL_PHRASES):
        return True, stripped

    return False, stripped


async def answer_query(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID | None,
    query: str,
    top_k: int | None = None,
) -> RagQueryResponse:
    t0 = time.perf_counter()
    effective_top_k = top_k or settings.RAG_TOP_K

    retrieved = await retrieve_hybrid_chunks(
        db,
        organization_id=organization_id,
        query=query,
        top_k=effective_top_k,
    )
    top_score: float | None = (
        max(chunk.cosine_similarity for chunk in retrieved) if retrieved else None
    )

    if not retrieved or top_score is None or top_score < settings.RAG_SIMILARITY_THRESHOLD:
        latency_ms = (time.perf_counter() - t0) * 1000.0
        log_row = RagQueryLog(
            organization_id=organization_id,
            user_id=user_id,
            query=query,
            answer=DEFAULT_REFUSAL_MESSAGE,
            refused=True,
            citations_json=[],
            top_score=top_score,
            latency_ms=latency_ms,
        )
        db.add(log_row)
        await db.commit()
        return RagQueryResponse(
            query=query,
            answer=DEFAULT_REFUSAL_MESSAGE,
            refused=True,
            citations=[],
            latency_ms=latency_ms,
        )

    focused_chunks = _select_focused_chunks(retrieved, top_score)
    context_blocks = [
        f"[Source {idx}: {chunk.filename} (chunk {chunk.chunk_index})]\n{chunk.content}"
        for idx, chunk in enumerate(focused_chunks, start=1)
    ]
    user_prompt = "Context:\n" + "\n\n".join(context_blocks) + f"\n\nQuestion: {query}"

    llm = get_llm_provider()
    llm_resp = await llm.generate(
        prompt=user_prompt,
        system_prompt=RAG_SYSTEM_PROMPT,
        temperature=0.0,
        max_tokens=settings.HF_MAX_NEW_TOKENS,
    )
    await log_llm_usage(
        db,
        organization_id=organization_id,
        user_id=user_id,
        feature="rag",
        llm_response=llm_resp,
        commit=False,
    )

    refused, answer_text = _parse_grounded_response(llm_resp.text)
    if not refused:
        is_entailed, _ = await verify_answer_entailment(answer_text, focused_chunks)
        if not is_entailed:
            refused = True
            answer_text = DEFAULT_REFUSAL_MESSAGE

    if refused:
        citations: list[CitationOut] = []
    else:
        citations = [
            CitationOut(
                document_id=chunk.document_id,
                filename=chunk.filename,
                chunk_id=chunk.chunk_id,
                chunk_index=chunk.chunk_index,
                excerpt=chunk.content,
                score=chunk.cosine_similarity,
            )
            for chunk in focused_chunks
        ]

    latency_ms = (time.perf_counter() - t0) * 1000.0
    log_row = RagQueryLog(
        organization_id=organization_id,
        user_id=user_id,
        query=query,
        answer=answer_text,
        refused=refused,
        citations_json=[c.model_dump(mode="json") for c in citations],
        top_score=top_score,
        latency_ms=latency_ms,
    )
    db.add(log_row)
    await db.commit()

    return RagQueryResponse(
        query=query,
        answer=answer_text,
        refused=refused,
        citations=citations,
        latency_ms=latency_ms,
    )
