"""M4 black-box tests for Web UI build, route definitions, Dockerfile.ui, and Nginx contract."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import yaml

HOST_ABS_PATTERNS = [
    re.compile(r"(?<![A-Za-z0-9_.-])[A-Za-z]:[\\/]"),
    re.compile(r"(?:^|[\s\"'(=:])/(?:Users|home|mnt)/", re.MULTILINE),
]


def test_ui_files_nginx_contract_and_path_hygiene(repo_root: Path) -> None:
    """UI config, Dockerfile.ui, nginx.conf, and docker-compose ui service match SPEC.md §4.7."""
    required_files = [
        repo_root / "ui" / "package.json",
        repo_root / "ui" / "vite.config.ts",
        repo_root / "ui" / "nginx.conf",
        repo_root / "docker" / "Dockerfile.ui",
    ]
    workspace_tail = repo_root.name.lower()

    for path in required_files:
        assert path.is_file(), f"Missing required M4 UI file: {path}"
        content = path.read_text(encoding="utf-8")
        lowered = content.lower()
        assert str(repo_root).lower() not in lowered
        assert f"/{workspace_tail}" not in lowered and f"\\{workspace_tail}" not in lowered
        for pattern in HOST_ABS_PATTERNS:
            match = pattern.search(content)
            assert match is None, (
                f"Absolute host path {match.group(0)!r} found in {path.relative_to(repo_root)}"
            )

    pkg = json.loads((repo_root / "ui" / "package.json").read_text(encoding="utf-8"))
    assert "build" in pkg.get("scripts", {})

    nginx_conf = (repo_root / "ui" / "nginx.conf").read_text(encoding="utf-8")
    assert re.search(r"client_max_body_size\s+25m\s*;", nginx_conf), (
        "ui/nginx.conf must set client_max_body_size 25m;"
    )
    assert "/health" in nginx_conf and '"ok"' in nginx_conf
    assert re.search(r"location\s+/api/\s*\{", nginx_conf)
    assert "proxy_pass http://api:8000/api/;" in nginx_conf
    assert "index.html" in nginx_conf

    compose = yaml.safe_load((repo_root / "docker-compose.yml").read_text(encoding="utf-8"))
    services = compose.get("services", {})
    assert "ui" in services, "docker-compose.yml must define the ui service"
    ui_build = services["ui"].get("build")
    if isinstance(ui_build, dict):
        assert not Path(str(ui_build.get("context", "."))).is_absolute()
        if ui_build.get("dockerfile"):
            assert not Path(str(ui_build["dockerfile"])).is_absolute()


def test_ui_dist_build_and_required_routes(repo_root: Path) -> None:
    """UI builds cleanly to ui/dist/index.html and defines all required client routes."""
    ui_dir = repo_root / "ui"
    dist_index = ui_dir / "dist" / "index.html"

    if not dist_index.is_file():
        npm_bin = "npm.cmd" if os.name == "nt" else "npm"
        res = subprocess.run(
            [npm_bin, "run", "build"],
            cwd=str(ui_dir),
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, f"UI build failed:\n{res.stdout}\n{res.stderr}"

    assert dist_index.is_file(), "ui/dist/index.html must exist after build"
    index_html = dist_index.read_text(encoding="utf-8")
    assert "<script" in index_html.lower()

    src_dir = ui_dir / "src"
    assert src_dir.is_dir(), "ui/src directory missing"
    src_text = "\n".join(
        p.read_text(encoding="utf-8")
        for p in sorted(src_dir.rglob("*"))
        if p.is_file() and p.suffix in {".ts", ".tsx", ".js", ".jsx"}
    )
    for route in ("/login", "/register", "/", "/tickets", "/approvals", "/admin"):
        assert f'"{route}"' in src_text or f"'{route}'" in src_text, (
            f"Required UI route {route!r} not found under ui/src/"
        )
