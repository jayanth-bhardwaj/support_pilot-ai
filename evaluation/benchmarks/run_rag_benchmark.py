import argparse
import asyncio
import inspect
import json
import os
import re
import time
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
from sentence_transformers import CrossEncoder
from sqlalchemy import delete, func
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from backend.app.config import settings
from backend.app.db.models_auth import Organization
from backend.app.db.models_rag import Document, DocumentChunk
from backend.app.services.embeddings import embed_texts
from backend.app.services.ingestion import (
    ALLOWED_EXTENSIONS,
    chunk_text,
    compute_sha256,
    extract_text,
    resolve_file_type,
    sanitize_filename,
)
from backend.app.services.llm.factory import get_llm_provider
from backend.app.services.rag import (
    _load_nli_model_sync,
    answer_query,
    get_nli_model,
    retrieve_hybrid_chunks,
)


def load_qa_dataset(qa_path: Path, limit: int | None = None) -> list[dict[str, Any]]:
    if not qa_path.is_file():
        raise FileNotFoundError(f"QA dataset not found: {qa_path}")

    rows: list[dict[str, Any]] = []
    with qa_path.open("r", encoding="utf-8") as fh:
        for line_num, raw_line in enumerate(fh, start=1):
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                item = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSON on line {line_num} of {qa_path}: {exc}") from exc
            if "question" not in item or "in_scope" not in item:
                raise ValueError(f"Line {line_num} of {qa_path} missing required 'question' or 'in_scope'")
            rows.append(item)

    if limit is not None:
        if limit <= 0:
            raise ValueError("--limit must be a positive integer")
        rows = rows[:limit]
    return rows


def compute_retrieval_metrics(
    retrieved_docs: Sequence[str],
    expected_doc: str | Sequence[str],
    k: int = 5,
) -> dict[str, float]:
    if k <= 0:
        raise ValueError("k must be positive")

    top_docs = list(retrieved_docs)[:k]
    if isinstance(expected_doc, str):
        targets = {expected_doc} if expected_doc else set()
    else:
        targets = {str(doc) for doc in expected_doc if doc}

    if not top_docs or not targets:
        return {
            "recall_at_5": 0.0,
            "precision_at_5": 0.0,
            "mrr": 0.0,
        }

    hit_ranks = [rank for rank, doc in enumerate(top_docs, start=1) if doc in targets]
    recall = 1.0 if hit_ranks else 0.0
    precision = float(len(hit_ranks)) / float(len(top_docs))
    mrr = 1.0 / float(hit_ranks[0]) if hit_ranks else 0.0
    return {
        "recall_at_5": recall,
        "precision_at_5": precision,
        "mrr": mrr,
    }


def _split_nli_spans(text: str, max_spans: int, *, include_full: bool = True) -> list[str]:
    cleaned = text.strip()
    if not cleaned:
        return []

    spans: list[str] = []
    seen: set[str] = set()
    if include_full and len(cleaned) >= 8:
        spans.append(cleaned)
        seen.add(cleaned)

    for part in re.split(r"(?<=[.!?])\s+|\n+", cleaned):
        candidate = part.strip()
        if len(candidate) < 8 or candidate in seen:
            continue
        spans.append(candidate)
        seen.add(candidate)
        if len(spans) >= max_spans:
            break

    if not spans:
        spans.append(cleaned)
    return spans


def _predict_nli_probs(model: Any, pairs: list[tuple[str, str]]) -> list[tuple[float, float, float]]:
    predict_fn = model.predict
    try:
        sig = inspect.signature(predict_fn)
        params = sig.parameters
        accepts_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        kwargs: dict[str, Any] = {}
        if accepts_kwargs or "apply_softmax" in params:
            kwargs["apply_softmax"] = True
        if accepts_kwargs or "show_progress_bar" in params:
            kwargs["show_progress_bar"] = False
        raw = predict_fn(pairs, **kwargs)
    except (TypeError, ValueError):
        raw = predict_fn(pairs)

    return [(float(row[0]), float(row[1]), float(row[2])) for row in raw]


def evaluate_faithfulness(
    answer: str,
    contexts: Sequence[str],
    nli_model: CrossEncoder | Any | None = None,
) -> float:
    cleaned_answer = (answer or "").strip()
    valid_contexts = [ctx.strip() for ctx in contexts if ctx and ctx.strip()]
    if not cleaned_answer or not valid_contexts:
        return 0.0

    premise_spans: list[str] = []
    seen_premises: set[str] = set()
    for ctx in valid_contexts:
        for span in _split_nli_spans(ctx, max_spans=8, include_full=True):
            if span not in seen_premises:
                premise_spans.append(span)
                seen_premises.add(span)
            if len(premise_spans) >= 24:
                break
        if len(premise_spans) >= 24:
            break

    hypothesis_spans = _split_nli_spans(cleaned_answer, max_spans=6, include_full=False)
    if not premise_spans or not hypothesis_spans:
        return 0.0

    model = nli_model if nli_model is not None else _load_nli_model_sync(settings.NLI_MODEL_ID)

    # Label order for cross-encoder/nli-deberta-v3-small: 0=contradiction, 1=entailment, 2=neutral
    pairs = [(premise, hyp) for hyp in hypothesis_spans for premise in premise_spans]
    probs = _predict_nli_probs(model, pairs)

    num_premises = len(premise_spans)
    hyp_scores: list[float] = []
    for hyp_idx in range(len(hypothesis_spans)):
        start = hyp_idx * num_premises
        slice_probs = probs[start : start + num_premises]
        max_entailment = max(entailment for _, entailment, _ in slice_probs)
        hyp_scores.append(max(0.0, min(1.0, float(max_entailment))))

    return float(np.mean(hyp_scores)) if hyp_scores else 0.0


async def _ingest_corpus(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    corpus_dir: Path,
) -> tuple[int, int]:
    if not corpus_dir.is_dir():
        raise FileNotFoundError(f"Corpus directory not found: {corpus_dir}")

    files = sorted(
        path
        for path in corpus_dir.iterdir()
        if path.is_file() and path.suffix.lower() in ALLOWED_EXTENSIONS
    )
    if not files:
        raise ValueError(f"No supported KB files found in {corpus_dir}")

    total_chunks = 0
    for file_path in files:
        sanitized = sanitize_filename(file_path.name)
        file_type = resolve_file_type(sanitized)
        raw_bytes = file_path.read_bytes()
        extracted_text = extract_text(file_path, file_type)
        chunks = chunk_text(extracted_text)
        if not chunks:
            raise ValueError(f"Document produced zero chunks: {file_path}")

        vectors = await embed_texts(chunks)
        doc = Document(
            organization_id=organization_id,
            uploaded_by=None,
            filename=file_path.name,
            file_type=file_type,
            content_hash=compute_sha256(raw_bytes),
            storage_path=file_path.as_posix(),
            status="completed",
            error_message=None,
            chunk_count=len(chunks),
        )
        db.add(doc)
        await db.flush()

        for idx, (chunk_content, vector) in enumerate(zip(chunks, vectors)):
            db.add(
                DocumentChunk(
                    organization_id=organization_id,
                    document_id=doc.id,
                    chunk_index=idx,
                    content=chunk_content,
                    metadata_json={
                        "filename": file_path.name,
                        "file_type": file_type,
                        "chunk_index": idx,
                    },
                    embedding=vector,
                    search_vector=func.to_tsvector("english", chunk_content),
                )
            )
        total_chunks += len(chunks)

    await db.commit()
    return len(files), total_chunks


def _render_markdown_report(report: dict[str, Any]) -> str:
    m = report["metrics"]
    lines = [
        "# Hybrid RAG Evaluation Benchmark Report",
        "",
        f"- **Corpus Directory:** `{report['corpus_dir']}` ({report['corpus_documents']} documents, {report['corpus_chunks']} chunks)",
        f"- **QA Dataset:** `{report['qa_file']}` ({report['total_queries']} queries: {report['in_scope_count']} in-scope, {report['out_of_scope_count']} out-of-scope)",
        f"- **Embedding Model:** `{report['embedding_model']}`",
        f"- **LLM Provider / Model:** `{report['llm_provider']}` / `{report['llm_model']}`",
        f"- **NLI Faithfulness Model:** `{report['nli_model']}`",
        "",
        "## Aggregate Metrics",
        "",
        "| Metric | Value |",
        "| --- | ---: |",
        f"| Recall@5 (in-scope) | {m['recall_at_5']:.4f} |",
        f"| Precision@5 (in-scope) | {m['precision_at_5']:.4f} |",
        f"| MRR (in-scope) | {m['mrr']:.4f} |",
        f"| In-Scope Answered Rate | {m['in_scope_answered_rate']:.4f} ({report['in_scope_answered_count']}/{report['in_scope_count']}) |",
        f"| Citation Accuracy (answered in-scope) | {m['citation_accuracy']:.4f} |",
        f"| Faithfulness (NLI entailment, answered in-scope) | {m['faithfulness']:.4f} |",
        f"| Out-of-Scope Refusal Rate | {m['out_of_scope_refusal_rate']:.4f} ({report['out_of_scope_refused_count']}/{report['out_of_scope_count']}) |",
        f"| Avg Latency (ms) | {m['avg_latency_ms']:.2f} |",
        f"| P95 Latency (ms) | {m['p95_latency_ms']:.2f} |",
        "",
    ]
    return "\n".join(lines)


async def run_rag_benchmark(
    corpus_dir: Path,
    qa_file: Path,
    output_dir: Path,
    *,
    limit: int | None = None,
    database_url: str | None = None,
) -> dict[str, Any]:
    qa_rows = load_qa_dataset(qa_file, limit=limit)
    if not qa_rows:
        raise ValueError(f"QA file contains zero rows: {qa_file}")

    effective_db_url = database_url or os.environ.get("DATABASE_URL") or settings.DATABASE_URL
    if effective_db_url.startswith("postgresql://"):
        effective_db_url = effective_db_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    engine = create_async_engine(effective_db_url, pool_pre_ping=True, future=True)
    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )

    provider = get_llm_provider()
    nli_model = await get_nli_model()

    org_id: uuid.UUID | None = None
    in_scope_recalls: list[float] = []
    in_scope_precisions: list[float] = []
    in_scope_mrrs: list[float] = []
    in_scope_answered_count = 0
    in_scope_citation_hits = 0
    in_scope_faithfulness_scores: list[float] = []
    out_of_scope_count = 0
    out_of_scope_refused_count = 0
    latencies_ms: list[float] = []
    per_query_results: list[dict[str, Any]] = []

    try:
        async with session_factory() as db:
            benchmark_slug = f"rag-benchmark-eval-{uuid.uuid4().hex[:8]}"
            org = Organization(name="RAG Benchmark Evaluation", slug=benchmark_slug)
            db.add(org)
            await db.commit()
            await db.refresh(org)
            org_id = org.id

            corpus_docs, corpus_chunks = await _ingest_corpus(
                db,
                organization_id=org.id,
                corpus_dir=corpus_dir,
            )

            for idx, row in enumerate(qa_rows, start=1):
                question = str(row["question"])
                in_scope = bool(row["in_scope"])
                expected_doc = row.get("expected_doc")

                if in_scope:
                    if not expected_doc:
                        raise ValueError(f"In-scope QA item {row.get('id', idx)} missing 'expected_doc'")
                    retrieved = await retrieve_hybrid_chunks(
                        db,
                        organization_id=org.id,
                        query=question,
                        top_k=5,
                    )
                    retrieved_docs = [chunk.filename for chunk in retrieved]
                    ret_metrics = compute_retrieval_metrics(retrieved_docs, str(expected_doc), k=5)
                    in_scope_recalls.append(ret_metrics["recall_at_5"])
                    in_scope_precisions.append(ret_metrics["precision_at_5"])
                    in_scope_mrrs.append(ret_metrics["mrr"])

                    t0 = time.perf_counter()
                    response = await answer_query(
                        db,
                        organization_id=org.id,
                        user_id=None,
                        query=question,
                        top_k=5,
                    )
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    latencies_ms.append(elapsed_ms)

                    cited_docs = [c.filename for c in response.citations]
                    answered = not response.refused
                    citation_hit = answered and (str(expected_doc) in cited_docs)
                    faithfulness_score: float | None = None
                    if answered:
                        in_scope_answered_count += 1
                        if citation_hit:
                            in_scope_citation_hits += 1
                        faithfulness_score = await asyncio.to_thread(
                            evaluate_faithfulness,
                            response.answer,
                            [c.excerpt for c in response.citations],
                            nli_model,
                        )
                        in_scope_faithfulness_scores.append(faithfulness_score)

                    per_query_results.append(
                        {
                            "id": row.get("id", f"qa-{idx:03d}"),
                            "in_scope": True,
                            "expected_doc": expected_doc,
                            "retrieved_docs": retrieved_docs,
                            "recall_at_5": round(ret_metrics["recall_at_5"], 4),
                            "precision_at_5": round(ret_metrics["precision_at_5"], 4),
                            "mrr": round(ret_metrics["mrr"], 4),
                            "refused": response.refused,
                            "cited_docs": cited_docs,
                            "citation_hit": citation_hit,
                            "faithfulness": round(faithfulness_score, 4) if faithfulness_score is not None else None,
                            "latency_ms": round(elapsed_ms, 2),
                        }
                    )
                else:
                    out_of_scope_count += 1
                    t0 = time.perf_counter()
                    response = await answer_query(
                        db,
                        organization_id=org.id,
                        user_id=None,
                        query=question,
                        top_k=5,
                    )
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    latencies_ms.append(elapsed_ms)

                    if response.refused:
                        out_of_scope_refused_count += 1

                    per_query_results.append(
                        {
                            "id": row.get("id", f"qa-{idx:03d}"),
                            "in_scope": False,
                            "expected_doc": None,
                            "refused": response.refused,
                            "cited_docs": [c.filename for c in response.citations],
                            "latency_ms": round(elapsed_ms, 2),
                        }
                    )

                if idx % 10 == 0 or idx == len(qa_rows):
                    print(f"RAG eval progress: {idx}/{len(qa_rows)}", flush=True)
    finally:
        if org_id is not None:
            try:
                async with session_factory() as cleanup_db:
                    await cleanup_db.execute(delete(Organization).where(Organization.id == org_id))
                    await cleanup_db.commit()
            except Exception as exc:
                print(f"Warning: failed to clean up benchmark org {org_id}: {exc}", flush=True)
        await engine.dispose()

    in_scope_count = len(in_scope_recalls)
    recall_at_5 = round(float(np.mean(in_scope_recalls)), 4) if in_scope_recalls else 0.0
    precision_at_5 = round(float(np.mean(in_scope_precisions)), 4) if in_scope_precisions else 0.0
    mrr = round(float(np.mean(in_scope_mrrs)), 4) if in_scope_mrrs else 0.0
    in_scope_answered_rate = (
        round(float(in_scope_answered_count) / float(in_scope_count), 4)
        if in_scope_count > 0
        else 0.0
    )
    citation_accuracy = (
        round(float(in_scope_citation_hits) / float(in_scope_answered_count), 4)
        if in_scope_answered_count > 0
        else 0.0
    )
    faithfulness = (
        round(float(np.mean(in_scope_faithfulness_scores)), 4)
        if in_scope_faithfulness_scores
        else 0.0
    )
    out_of_scope_refusal_rate = (
        round(float(out_of_scope_refused_count) / float(out_of_scope_count), 4)
        if out_of_scope_count > 0
        else 0.0
    )
    avg_latency_ms = round(float(np.mean(latencies_ms)), 2) if latencies_ms else 0.0
    p95_latency_ms = round(float(np.percentile(latencies_ms, 95)), 2) if latencies_ms else 0.0

    metrics_summary = {
        "recall_at_5": recall_at_5,
        "precision_at_5": precision_at_5,
        "mrr": mrr,
        "in_scope_answered_rate": in_scope_answered_rate,
        "citation_accuracy": citation_accuracy,
        "faithfulness": faithfulness,
        "out_of_scope_refusal_rate": out_of_scope_refusal_rate,
        "avg_latency_ms": avg_latency_ms,
        "p95_latency_ms": p95_latency_ms,
    }

    report: dict[str, Any] = {
        "corpus_dir": corpus_dir.as_posix(),
        "qa_file": qa_file.as_posix(),
        "corpus_documents": corpus_docs,
        "corpus_chunks": corpus_chunks,
        "total_queries": len(qa_rows),
        "in_scope_count": in_scope_count,
        "in_scope_answered_count": in_scope_answered_count,
        "out_of_scope_count": out_of_scope_count,
        "out_of_scope_refused_count": out_of_scope_refused_count,
        "embedding_model": settings.EMBEDDING_MODEL_ID,
        "llm_provider": provider.provider_name,
        "llm_model": provider.model_name,
        "nli_model": settings.NLI_MODEL_ID,
        **metrics_summary,
        "metrics": metrics_summary,
        "per_query_results": per_query_results,
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "rag_benchmark.json"
    md_path = output_dir / "rag_benchmark.md"
    json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    md_path.write_text(_render_markdown_report(report), encoding="utf-8")

    return report


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run end-to-end Hybrid RAG evaluation against PostgreSQL + pgvector."
    )
    parser.add_argument(
        "--corpus-dir",
        type=Path,
        default=Path("evaluation/data/kb_corpus"),
        help="Directory containing Knowledge Base corpus documents",
    )
    parser.add_argument(
        "--qa-file",
        type=Path,
        default=Path("evaluation/data/rag_eval_qa.jsonl"),
        help="Path to RAG evaluation Q&A JSONL file",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("evaluation/reports"),
        help="Directory to write rag_benchmark.json and rag_benchmark.md",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional limit on number of Q&A rows to evaluate (for smoke runs)",
    )
    args = parser.parse_args()

    report = asyncio.run(
        run_rag_benchmark(
            args.corpus_dir,
            args.qa_file,
            args.output_dir,
            limit=args.limit,
        )
    )
    m = report["metrics"]
    print(
        f"RAG Benchmark complete ({report['total_queries']} queries): "
        f"recall@5={m['recall_at_5']:.4f}, mrr={m['mrr']:.4f}, "
        f"citation_acc={m['citation_accuracy']:.4f}, faithfulness={m['faithfulness']:.4f}, "
        f"oos_refusal={m['out_of_scope_refusal_rate']:.4f}"
    )


if __name__ == "__main__":
    main()
