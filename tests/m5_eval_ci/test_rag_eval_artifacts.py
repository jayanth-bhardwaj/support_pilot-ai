"""M5 black-box tests for RAG eval corpus, QA dataset, benchmark reports, Colab notebook, and CLI."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path


def test_kb_corpus_and_rag_eval_qa_dataset(repo_root: Path) -> None:
    """kb_corpus has docs and rag_eval_qa.jsonl has >=60 rows (>=50 in-scope, >=5 out-of-scope)."""
    corpus_dir = repo_root / "evaluation" / "data" / "kb_corpus"
    qa_path = repo_root / "evaluation" / "data" / "rag_eval_qa.jsonl"

    assert corpus_dir.is_dir(), f"Missing KB corpus dir: {corpus_dir}"
    corpus_files = {p.name: p for p in corpus_dir.rglob("*") if p.is_file()}
    assert len(corpus_files) >= 1, "evaluation/data/kb_corpus must contain at least one KB file"

    assert qa_path.is_file(), f"Missing RAG eval QA dataset: {qa_path}"
    rows = [
        json.loads(line)
        for line in qa_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(rows) >= 60, f"Expected >= 60 Q&A pairs, found {len(rows)}"

    in_scope_rows = [r for r in rows if r.get("in_scope", True) is True]
    oos_rows = [r for r in rows if r.get("in_scope") is False]

    assert len(in_scope_rows) >= 50, f"Expected >= 50 in-scope pairs, found {len(in_scope_rows)}"
    assert len(oos_rows) >= 5, f"Expected >= 5 out-of-scope queries, found {len(oos_rows)}"

    for idx, row in enumerate(rows):
        q_text = row.get("question") or row.get("query") or ""
        assert isinstance(q_text, str) and q_text.strip(), f"Row {idx} missing question/query"

    for idx, row in enumerate(in_scope_rows):
        expected_doc = row.get("expected_doc")
        assert isinstance(expected_doc, str) and expected_doc.strip(), (
            f"In-scope row {idx} missing expected_doc"
        )
        assert expected_doc in corpus_files or (corpus_dir / expected_doc).is_file(), (
            f"In-scope row {idx} references unknown expected_doc={expected_doc!r}"
        )


def test_rag_benchmark_reports_schema(repo_root: Path) -> None:
    """evaluation/reports/rag_benchmark.json and .md exist with valid measured metrics."""
    json_path = repo_root / "evaluation" / "reports" / "rag_benchmark.json"
    md_path = repo_root / "evaluation" / "reports" / "rag_benchmark.md"
    assert json_path.is_file(), f"Missing RAG benchmark JSON: {json_path}"
    assert md_path.is_file(), f"Missing RAG benchmark Markdown: {md_path}"

    report = json.loads(json_path.read_text(encoding="utf-8"))
    assert report["in_scope_count"] >= 50
    assert report["out_of_scope_count"] >= 5

    for metric in (
        "recall_at_5",
        "precision_at_5",
        "mrr",
        "citation_accuracy",
        "faithfulness",
        "out_of_scope_refusal_rate",
    ):
        val = report[metric]
        assert isinstance(val, (int, float)), f"Metric {metric} must be numeric"
        assert 0.0 <= float(val) <= 1.0, f"Metric {metric}={val} out of [0, 1]"

    assert report["avg_latency_ms"] > 0

    md_text = md_path.read_text(encoding="utf-8").lower()
    assert "faithfulness" in md_text
    assert "mrr" in md_text
    assert "recall" in md_text
    assert "refusal" in md_text


def test_colab_rag_evaluation_notebook_contract(repo_root: Path) -> None:
    """colab_rag_evaluation.ipynb is valid nbformat 4 targeting 7B-8B model and T4 quantization."""
    nb_path = repo_root / "evaluation" / "benchmarks" / "colab_rag_evaluation.ipynb"
    assert nb_path.is_file(), f"Missing Colab RAG notebook: {nb_path}"

    nb = json.loads(nb_path.read_text(encoding="utf-8"))
    assert nb.get("nbformat") == 4
    assert isinstance(nb.get("nbformat_minor"), int)
    cells = nb.get("cells")
    assert isinstance(cells, list) and len(cells) >= 3

    combined_parts: list[str] = []
    for cell in cells:
        assert cell.get("cell_type") in {"markdown", "code", "raw"}
        src = cell.get("source", "")
        if isinstance(src, list):
            src = "".join(src)
        combined_parts.append(src)

    combined = "\n".join(combined_parts)
    assert re.search(r"(?:7B|8B|7b|8b)", combined), "Colab RAG notebook must target a 7B-8B model"
    assert "bitsandbytes" in combined or "4bit" in combined.lower() or "load_in_4bit" in combined
    assert "t4" in combined.lower() or "cuda" in combined.lower()


def test_run_rag_benchmark_cli_smoke(
    repo_root: Path,
    tmp_path: Path,
    test_database_url: str,
    test_redis_url: str,
    ensure_test_db_and_migrations: None,
) -> None:
    """End-to-end smoke check of run_rag_benchmark CLI with --limit 3 against real Postgres+pgvector."""
    env = os.environ.copy()
    env["DATABASE_URL"] = test_database_url
    env["REDIS_URL"] = test_redis_url
    env.setdefault("PYTHONUNBUFFERED", "1")

    cmd = [
        sys.executable,
        "-m",
        "evaluation.benchmarks.run_rag_benchmark",
        "--corpus-dir",
        str(repo_root / "evaluation" / "data" / "kb_corpus"),
        "--qa-file",
        str(repo_root / "evaluation" / "data" / "rag_eval_qa.jsonl"),
        "--output-dir",
        str(tmp_path),
        "--limit",
        "3",
    ]
    res = subprocess.run(
        cmd,
        cwd=str(repo_root),
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=240,
    )
    assert res.returncode == 0, (
        f"run_rag_benchmark smoke failed (code {res.returncode}):\n"
        f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
    )

    smoke_json = tmp_path / "rag_benchmark.json"
    smoke_md = tmp_path / "rag_benchmark.md"
    assert smoke_json.is_file(), "Smoke run did not generate rag_benchmark.json"
    assert smoke_md.is_file(), "Smoke run did not generate rag_benchmark.md"

    report = json.loads(smoke_json.read_text(encoding="utf-8"))
    total_eval = report["in_scope_count"] + report["out_of_scope_count"]
    assert 1 <= total_eval <= 6
    assert 0.0 <= report["recall_at_5"] <= 1.0
    assert 0.0 <= report["precision_at_5"] <= 1.0
    assert 0.0 <= report["mrr"] <= 1.0
    assert 0.0 <= report["citation_accuracy"] <= 1.0
    assert 0.0 <= report["faithfulness"] <= 1.0
    assert 0.0 <= report["out_of_scope_refusal_rate"] <= 1.0
    assert report["avg_latency_ms"] > 0
