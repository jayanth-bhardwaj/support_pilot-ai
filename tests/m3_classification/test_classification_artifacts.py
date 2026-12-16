"""M3 black-box tests for dataset, classification benchmark reports, and Colab notebook."""

from __future__ import annotations

import json
import re
from pathlib import Path

from tests.m3_classification.test_tickets_and_classification import (
    CATEGORIES,
    DEPARTMENTS,
    INTENTS,
    PRIORITIES,
    SENTIMENTS,
)

FIELDS = ("category", "priority", "sentiment", "intent", "department")


def test_tickets_dataset_size_and_taxonomy_coverage(repo_root: Path) -> None:
    """evaluation/data/tickets_dataset.jsonl has >= 180 rows covering all taxonomy labels."""
    dataset_path = repo_root / "evaluation" / "data" / "tickets_dataset.jsonl"
    assert dataset_path.is_file(), f"Missing dataset: {dataset_path}"

    rows = [
        json.loads(line)
        for line in dataset_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(rows) >= 180, f"Expected >= 180 rows, found {len(rows)}"

    seen: dict[str, set[str]] = {field: set() for field in FIELDS}
    for idx, row in enumerate(rows):
        assert isinstance(row.get("subject"), str) and row["subject"].strip(), f"Row {idx} empty subject"
        assert isinstance(row.get("description"), str) and row["description"].strip(), (
            f"Row {idx} empty description"
        )
        assert row["category"] in CATEGORIES
        assert row["priority"] in PRIORITIES
        assert row["sentiment"] in SENTIMENTS
        assert row["intent"] in INTENTS
        assert row["department"] in DEPARTMENTS
        for field in FIELDS:
            seen[field].add(row[field])

    assert seen["category"] == CATEGORIES
    assert seen["priority"] == PRIORITIES
    assert seen["sentiment"] == SENTIMENTS
    assert seen["intent"] == INTENTS
    assert seen["department"] == DEPARTMENTS


def test_classification_benchmark_reports_schema(repo_root: Path) -> None:
    """classification_benchmark.json and .md exist and match SPEC.md Section 4.3 schema."""
    json_path = repo_root / "evaluation" / "reports" / "classification_benchmark.json"
    md_path = repo_root / "evaluation" / "reports" / "classification_benchmark.md"
    assert json_path.is_file(), f"Missing benchmark JSON: {json_path}"
    assert md_path.is_file(), f"Missing benchmark Markdown: {md_path}"

    report = json.loads(json_path.read_text(encoding="utf-8"))
    assert isinstance(report.get("dataset"), str) and report["dataset"]
    assert report["total_samples"] >= 180
    assert report["train_samples"] > 0
    assert report["test_samples"] > 0
    assert report["train_samples"] + report["test_samples"] == report["total_samples"]

    for model_key in ("sklearn", "llm"):
        assert model_key in report, f"Missing {model_key!r} metrics in benchmark JSON"
        section = report[model_key]
        per_field = section["per_field"]
        assert set(per_field.keys()) == set(FIELDS)
        for field in FIELDS:
            acc = per_field[field]["accuracy"]
            f1 = per_field[field]["macro_f1"]
            assert 0.0 <= acc <= 1.0
            assert 0.0 <= f1 <= 1.0

        assert 0.0 <= section["mean_accuracy"] <= 1.0
        assert 0.0 <= section["mean_macro_f1"] <= 1.0
        assert section["avg_latency_ms"] > 0
        assert section["p95_latency_ms"] > 0

    assert report["sklearn"]["mean_accuracy"] >= 0.5

    md_text = md_path.read_text(encoding="utf-8").lower()
    assert "sklearn" in md_text
    assert "llm" in md_text
    assert "accuracy" in md_text
    assert "f1" in md_text


def test_colab_ticket_classification_notebook_contract(repo_root: Path) -> None:
    """colab_ticket_classification.ipynb is valid nbformat 4 targeting 7B-8B + T4 quantization."""
    nb_path = repo_root / "evaluation" / "benchmarks" / "colab_ticket_classification.ipynb"
    assert nb_path.is_file(), f"Missing Colab notebook: {nb_path}"

    nb = json.loads(nb_path.read_text(encoding="utf-8"))
    assert nb.get("nbformat") == 4
    assert isinstance(nb.get("nbformat_minor"), int)
    cells = nb.get("cells")
    assert isinstance(cells, list) and len(cells) >= 3

    all_sources: list[str] = []
    for cell in cells:
        assert cell.get("cell_type") in {"markdown", "code", "raw"}
        src = cell.get("source", "")
        if isinstance(src, list):
            src = "".join(src)
        all_sources.append(src)

    combined = "\n".join(all_sources)
    assert re.search(r"(?:7B|8B|7b|8b)", combined), "Colab notebook must target a 7B-8B model"
    assert "bitsandbytes" in combined or "4bit" in combined.lower() or "load_in_4bit" in combined
    assert "t4" in combined.lower() or "cuda" in combined.lower()
