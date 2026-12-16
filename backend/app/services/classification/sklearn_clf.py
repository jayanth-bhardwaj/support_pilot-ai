import json
import re
import threading
from pathlib import Path
from typing import Any

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline

from backend.app.services.classification.schema import (
    CLASSIFICATION_FIELDS,
    TicketClassification,
)

DEFAULT_DATASET_PATH = (
    Path(__file__).resolve().parents[4] / "evaluation" / "data" / "tickets_dataset.jsonl"
)

_clf_instance: "SklearnTicketClassifier | None" = None
_clf_lock = threading.Lock()


def build_extractive_summary(subject: str, description: str, max_length: int = 300) -> str:
    clean_subject = " ".join(subject.strip().split())
    clean_desc = " ".join(description.strip().split())
    if clean_desc:
        first_sentence = re.split(r"(?<=[.!?])\s+", clean_desc, maxsplit=1)[0].strip()
        summary = f"{clean_subject}: {first_sentence}" if clean_subject else first_sentence
    else:
        summary = clean_subject

    if len(summary) > max_length:
        summary = summary[: max_length - 3].rstrip() + "..."
    return summary


def load_tickets_jsonl(dataset_path: Path | None = None) -> list[dict[str, Any]]:
    path = dataset_path or DEFAULT_DATASET_PATH
    if not path.exists():
        fallback = Path("evaluation/data/tickets_dataset.jsonl")
        if fallback.exists():
            path = fallback
        else:
            raise FileNotFoundError(f"Ticket classification dataset not found at {path}")

    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            stripped = line.strip()
            if stripped:
                rows.append(json.loads(stripped))
    if not rows:
        raise ValueError(f"Ticket classification dataset at {path} is empty")
    return rows


def split_tickets_dataset(
    rows: list[dict[str, Any]],
    *,
    test_size: float = 0.3,
    random_state: int = 42,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    stratify_labels = [str(row["category"]) for row in rows]
    train_rows, test_rows = train_test_split(
        rows,
        test_size=test_size,
        random_state=random_state,
        stratify=stratify_labels,
    )
    return list(train_rows), list(test_rows)


def _combine_text(subject: str, description: str) -> str:
    return f"{subject.strip()}\n{description.strip()}".strip()


class SklearnTicketClassifier:
    def __init__(self, pipelines: dict[str, Pipeline]) -> None:
        self._pipelines = pipelines

    @classmethod
    def from_rows(cls, train_rows: list[dict[str, Any]]) -> "SklearnTicketClassifier":
        if not train_rows:
            raise ValueError("Cannot train SklearnTicketClassifier on empty training rows")

        texts = [_combine_text(row["subject"], row["description"]) for row in train_rows]
        pipelines: dict[str, Pipeline] = {}

        for field in CLASSIFICATION_FIELDS:
            labels = [str(row[field]) for row in train_rows]
            pipeline = Pipeline(
                [
                    (
                        "tfidf",
                        TfidfVectorizer(
                            ngram_range=(1, 2),
                            sublinear_tf=True,
                            max_features=10000,
                        ),
                    ),
                    (
                        "clf",
                        LogisticRegression(
                            max_iter=1000,
                            class_weight="balanced",
                            random_state=42,
                        ),
                    ),
                ]
            )
            pipeline.fit(texts, labels)
            pipelines[field] = pipeline

        return cls(pipelines)

    @classmethod
    def from_dataset(cls, dataset_path: Path | None = None) -> "SklearnTicketClassifier":
        rows = load_tickets_jsonl(dataset_path)
        train_rows, _ = split_tickets_dataset(rows, test_size=0.3, random_state=42)
        return cls.from_rows(train_rows)

    def predict(self, subject: str, description: str) -> TicketClassification:
        text = _combine_text(subject, description)
        predictions: dict[str, Any] = {}
        for field in CLASSIFICATION_FIELDS:
            predictions[field] = str(self._pipelines[field].predict([text])[0])
        predictions["summary"] = build_extractive_summary(subject, description)
        return TicketClassification.model_validate(predictions)


def get_sklearn_classifier() -> SklearnTicketClassifier:
    global _clf_instance
    if _clf_instance is not None:
        return _clf_instance
    with _clf_lock:
        if _clf_instance is None:
            _clf_instance = SklearnTicketClassifier.from_dataset()
        return _clf_instance


def classify_ticket_sklearn(subject: str, description: str) -> TicketClassification:
    return get_sklearn_classifier().predict(subject, description)
