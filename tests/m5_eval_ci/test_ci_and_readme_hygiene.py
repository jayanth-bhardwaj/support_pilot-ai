"""M5 black-box tests for CI workflow, verify_compose.sh quoting, and truthful README metrics."""

from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

from tests.m1_auth.test_health_and_migrations import _find_unquoted_shell_vars

HOST_ABS_PATTERNS = [
    re.compile(r"(?<![A-Za-z0-9_.-])[A-Za-z]:[\\/]"),
    re.compile(r"(?:^|[\s\"'(=:])/(?:Users|home|mnt)/", re.MULTILINE),
]


def _metric_present_in_text(text: str, value: float) -> bool:
    candidates = {
        f"{value:.4f}",
        f"{value:.3f}",
        f"{value:.2f}",
        f"{value * 100:.2f}",
        f"{value * 100:.1f}",
    }
    return any(c in text for c in candidates)


def test_github_actions_ci_workflow(repo_root: Path) -> None:
    """ci.yml parses cleanly, configures pgvector + redis, runs migrations/UI/pytest, and quotes paths."""
    ci_path = repo_root / ".github" / "workflows" / "ci.yml"
    assert ci_path.is_file(), f"Missing CI workflow: {ci_path}"

    raw = ci_path.read_text(encoding="utf-8")
    lowered = raw.lower()
    workspace_tail = repo_root.name.lower()
    assert str(repo_root).lower() not in lowered
    assert f"/{workspace_tail}" not in lowered and f"\\{workspace_tail}" not in lowered
    for pattern in HOST_ABS_PATTERNS:
        assert pattern.search(raw) is None

    wf = yaml.safe_load(raw)
    assert isinstance(wf, dict)
    jobs = wf.get("jobs", {})
    assert len(jobs) >= 1

    all_services: dict = {}
    all_runs: list[str] = []
    for job in jobs.values():
        if isinstance(job, dict):
            all_services.update(job.get("services") or {})
            for step in job.get("steps") or []:
                if isinstance(step, dict) and isinstance(step.get("run"), str):
                    all_runs.append(step["run"])

    service_images = " ".join(
        str(svc.get("image", "")) for svc in all_services.values() if isinstance(svc, dict)
    ).lower()
    assert "pgvector" in service_images, f"CI services must include pgvector, got {service_images!r}"
    assert "redis" in service_images, f"CI services must include redis, got {service_images!r}"

    combined_runs = "\n".join(all_runs)
    assert "alembic upgrade head" in combined_runs
    assert "npm" in combined_runs and "build" in combined_runs
    assert "pytest" in combined_runs

    # Check shell variable quoting in run: scripts (masking GitHub Actions ${{ ... }} expressions first)
    for run_script in all_runs:
        # Ensure any ${{ github.workspace }} inside run scripts is quoted if referenced
        unquoted_gh = re.search(r"(?<!\")\$\{\{\s*github\.workspace\s*\}\}", run_script)
        assert unquoted_gh is None, f"Unquoted github.workspace in CI run block:\n{run_script}"
        sanitized = re.sub(r"\$\{\{.*?\}\}", "GH_EXPR", run_script)
        violations = _find_unquoted_shell_vars(sanitized)
        assert not violations, f"Unquoted shell variable expansions in ci.yml: {violations}"


def test_verify_compose_script_quotes_expansions(repo_root: Path) -> None:
    """scripts/verify_compose.sh exists, quotes all expansions, and verifies compose + health."""
    script_path = repo_root / "scripts" / "verify_compose.sh"
    assert script_path.is_file(), f"Missing scripts/verify_compose.sh: {script_path}"

    text = script_path.read_text(encoding="utf-8")
    violations = _find_unquoted_shell_vars(text)
    assert not violations, f"Unquoted expansions in verify_compose.sh: {violations}"

    assert "compose" in text
    assert "8000" in text and "3000" in text and "/health" in text


def test_readme_truthful_benchmark_reporting(repo_root: Path) -> None:
    """README.md matches real measured report JSONs and does not fabricate Colab 7B/8B GPU metrics."""
    readme_path = repo_root / "README.md"
    assert readme_path.is_file(), "README.md is missing"
    readme = readme_path.read_text(encoding="utf-8")
    assert len(readme.strip()) > 200

    clf_report = json.loads(
        (repo_root / "evaluation" / "reports" / "classification_benchmark.json").read_text(
            encoding="utf-8"
        )
    )
    rag_report = json.loads(
        (repo_root / "evaluation" / "reports" / "rag_benchmark.json").read_text(
            encoding="utf-8"
        )
    )

    # Key real measured numbers from JSON reports must appear truthfully in README.md
    expected_values = [
        ("sklearn mean_accuracy", clf_report["sklearn"]["mean_accuracy"]),
        ("llm mean_accuracy", clf_report["llm"]["mean_accuracy"]),
        ("rag recall_at_5", rag_report["recall_at_5"]),
        ("rag precision_at_5", rag_report["precision_at_5"]),
        ("rag mrr", rag_report["mrr"]),
        ("rag citation_accuracy", rag_report["citation_accuracy"]),
        ("rag faithfulness", rag_report["faithfulness"]),
        ("rag out_of_scope_refusal_rate", rag_report["out_of_scope_refusal_rate"]),
    ]
    for label, val in expected_values:
        assert _metric_present_in_text(readme, float(val)), (
            f"README.md missing real measured {label}={val}"
        )

    # README must note Colab 7B/8B T4 notebooks as unexecuted/reproducible rather than fabricated
    readme_lower = readme.lower()
    assert "7b" in readme_lower or "8b" in readme_lower
    assert "colab" in readme_lower
    assert any(
        marker in readme_lower
        for marker in (
            "unexecuted",
            "not executed",
            "not been executed",
            "placeholder",
            "reproducible",
            "not run",
            "pending",
        )
    ), "README.md must clearly state Colab T4 GPU 7B-8B benchmarks are unexecuted/reproducible"
