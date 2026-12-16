import argparse
import asyncio
import json
import time
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.metrics import accuracy_score, f1_score

from backend.app.services.classification.llm_clf import classify_ticket_llm
from backend.app.services.classification.schema import (
    CATEGORIES,
    CLASSIFICATION_FIELDS,
    DEPARTMENTS,
    INTENTS,
    PRIORITIES,
    SENTIMENTS,
)
from backend.app.services.classification.sklearn_clf import (
    SklearnTicketClassifier,
    load_tickets_jsonl,
    split_tickets_dataset,
)
from backend.app.services.llm.factory import get_llm_provider

_FIELD_LABELS: dict[str, tuple[str, ...]] = {
    "category": CATEGORIES,
    "priority": PRIORITIES,
    "sentiment": SENTIMENTS,
    "intent": INTENTS,
    "department": DEPARTMENTS,
}


def _compute_metrics(
    test_rows: list[dict[str, Any]],
    predictions: list[dict[str, str]],
    latencies_ms: list[float],
) -> dict[str, Any]:
    per_field: dict[str, dict[str, float]] = {}
    accuracies: list[float] = []
    macro_f1s: list[float] = []

    for field in CLASSIFICATION_FIELDS:
        y_true = [str(row[field]) for row in test_rows]
        y_pred = [str(pred[field]) for pred in predictions]
        acc = float(accuracy_score(y_true, y_pred))
        macro_f1 = float(
            f1_score(
                y_true,
                y_pred,
                labels=list(_FIELD_LABELS[field]),
                average="macro",
                zero_division=0,
            )
        )
        per_field[field] = {
            "accuracy": round(acc, 4),
            "macro_f1": round(macro_f1, 4),
        }
        accuracies.append(acc)
        macro_f1s.append(macro_f1)

    avg_latency = float(np.mean(latencies_ms)) if latencies_ms else 0.0
    p95_latency = float(np.percentile(latencies_ms, 95)) if latencies_ms else 0.0

    return {
        "per_field": per_field,
        "mean_accuracy": round(float(np.mean(accuracies)), 4),
        "mean_macro_f1": round(float(np.mean(macro_f1s)), 4),
        "avg_latency_ms": round(avg_latency, 2),
        "p95_latency_ms": round(p95_latency, 2),
    }


def _render_markdown_report(report: dict[str, Any]) -> str:
    sk = report["sklearn"]
    llm = report["llm"]
    lines = [
        "# Ticket Classification Benchmark Report",
        "",
        f"- **Dataset:** `{report['dataset']}`",
        f"- **Total samples:** {report['total_samples']}",
        f"- **Train samples (70%):** {report['train_samples']}",
        f"- **Test samples (30%, stratified, `random_state=42`):** {report['test_samples']}",
        f"- **LLM Provider / Model:** `{llm.get('provider', 'hf')}` / `{llm.get('model', 'unknown')}`",
        f"- **LLM Valid JSON Rate:** {llm.get('valid_json_rate', 1.0):.2%} ({report['test_samples'] - llm.get('parse_failures', 0)}/{report['test_samples']})",
        "",
        "## Overall Comparison",
        "",
        "| Metric | scikit-learn (TF-IDF + LogReg) | Local LLM (`generate_json`) |",
        "| --- | ---: | ---: |",
        f"| Mean Accuracy | {sk['mean_accuracy']:.4f} | {llm['mean_accuracy']:.4f} |",
        f"| Mean Macro-F1 | {sk['mean_macro_f1']:.4f} | {llm['mean_macro_f1']:.4f} |",
        f"| Avg Latency (ms) | {sk['avg_latency_ms']:.2f} | {llm['avg_latency_ms']:.2f} |",
        f"| P95 Latency (ms) | {sk['p95_latency_ms']:.2f} | {llm['p95_latency_ms']:.2f} |",
        "",
        "## Per-Field Breakdown",
        "",
        "| Field | sklearn Accuracy | sklearn Macro-F1 | LLM Accuracy | LLM Macro-F1 |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for field in CLASSIFICATION_FIELDS:
        sk_f = sk["per_field"][field]
        llm_f = llm["per_field"][field]
        lines.append(
            f"| `{field}` | {sk_f['accuracy']:.4f} | {sk_f['macro_f1']:.4f} | "
            f"{llm_f['accuracy']:.4f} | {llm_f['macro_f1']:.4f} |"
        )
    lines.append("")
    return "\n".join(lines)


async def run_benchmark(dataset_path: Path, output_dir: Path) -> dict[str, Any]:
    rows = load_tickets_jsonl(dataset_path)
    train_rows, test_rows = split_tickets_dataset(rows, test_size=0.3, random_state=42)

    # 1. Evaluate scikit-learn baseline
    sklearn_clf = SklearnTicketClassifier.from_rows(train_rows)
    sklearn_preds: list[dict[str, str]] = []
    sklearn_latencies: list[float] = []
    for row in test_rows:
        t0 = time.perf_counter()
        pred = sklearn_clf.predict(row["subject"], row["description"])
        sklearn_latencies.append((time.perf_counter() - t0) * 1000.0)
        sklearn_preds.append(pred.model_dump())

    sklearn_metrics = _compute_metrics(test_rows, sklearn_preds, sklearn_latencies)

    # 2. Evaluate LLM classifier on the exact same held-out test split
    provider = get_llm_provider()
    llm_preds: list[dict[str, str]] = []
    llm_latencies: list[float] = []
    parse_failures = 0
    for idx, row in enumerate(test_rows, start=1):
        t0 = time.perf_counter()
        try:
            pred, _ = await classify_ticket_llm(
                row["subject"],
                row["description"],
                provider=provider,
            )
            llm_preds.append(pred.model_dump())
        except ValueError:
            parse_failures += 1
            llm_preds.append({field: "__invalid__" for field in CLASSIFICATION_FIELDS})
        llm_latencies.append((time.perf_counter() - t0) * 1000.0)
        if idx % 10 == 0 or idx == len(test_rows):
            print(f"LLM progress: {idx}/{len(test_rows)} (parse_failures={parse_failures})", flush=True)

    llm_metrics = _compute_metrics(test_rows, llm_preds, llm_latencies)
    llm_metrics["provider"] = provider.provider_name
    llm_metrics["model"] = provider.model_name
    llm_metrics["parse_failures"] = parse_failures
    llm_metrics["valid_json_rate"] = round(
        (len(test_rows) - parse_failures) / len(test_rows) if test_rows else 0.0, 4
    )

    report: dict[str, Any] = {
        "dataset": dataset_path.as_posix(),
        "total_samples": len(rows),
        "train_samples": len(train_rows),
        "test_samples": len(test_rows),
        "sklearn": sklearn_metrics,
        "llm": llm_metrics,
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "classification_benchmark.json"
    md_path = output_dir / "classification_benchmark.md"
    json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    md_path.write_text(_render_markdown_report(report), encoding="utf-8")

    return report


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Benchmark scikit-learn vs LLM ticket classification on a 70/30 stratified split."
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=Path("evaluation/data/tickets_dataset.jsonl"),
        help="Path to tickets JSONL dataset",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("evaluation/reports"),
        help="Directory to write classification_benchmark.json and .md",
    )
    args = parser.parse_args()

    report = asyncio.run(run_benchmark(args.dataset, args.output_dir))
    print(
        f"Benchmark complete ({report['test_samples']} test rows): "
        f"sklearn mean_acc={report['sklearn']['mean_accuracy']:.4f}, "
        f"llm mean_acc={report['llm']['mean_accuracy']:.4f}, "
        f"valid_json_rate={report['llm']['valid_json_rate']:.4f}"
    )


if __name__ == "__main__":
    main()
