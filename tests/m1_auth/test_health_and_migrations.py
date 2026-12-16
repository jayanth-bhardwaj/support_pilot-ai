"""M1 black-box tests for workspace path hygiene, Alembic migrations, and /health."""

from __future__ import annotations

import configparser
import re
from pathlib import Path

import asyncpg
import httpx
import pytest
import yaml

ABS_PATH_PATTERNS = [
    re.compile(r"(?<![A-Za-z0-9_.-])[A-Za-z]:[\\/]"),
    re.compile(r"(?:^|[\s\"'(=:])/(?:Users|home|mnt)/", re.MULTILINE),
]
EXTRA_HOST_PATH_PATTERN = re.compile(
    r"(?:^|[\s\"'(=:])/(?:var|opt|root)/", re.MULTILINE
)


def _find_unquoted_shell_vars(script_text: str) -> list[tuple[int, str]]:
    """Return (line_no, variable_token) for unquoted $VAR / ${VAR} expansions in shell script."""
    violations: list[tuple[int, str]] = []
    for line_no, raw_line in enumerate(script_text.splitlines(), start=1):
        # Strip trailing CR
        line = raw_line.rstrip("\r")
        i = 0
        n = len(line)
        in_single = False
        double_quote_depth = 0
        paren_stack: list[int] = []  # tracks double_quote_depth before entering $(...)

        while i < n:
            ch = line[i]
            if ch == "\\" and not in_single:
                i += 2
                continue
            if ch == "#" and not in_single and double_quote_depth == 0:
                # Start of comment when at start or preceded by whitespace
                if i == 0 or line[i - 1].isspace():
                    break
            if ch == "'" and double_quote_depth == 0:
                in_single = not in_single
                i += 1
                continue
            if not in_single:
                if ch == '"':
                    if double_quote_depth > 0:
                        double_quote_depth -= 1
                    else:
                        double_quote_depth += 1
                    i += 1
                    continue
                if ch == "$" and i + 1 < n:
                    nxt = line[i + 1]
                    # Arithmetic expansion $(( ... ))
                    if line[i : i + 3] == "$((":
                        i += 3
                        continue
                    # Command substitution $( ... ) — outer quotes cover its output if double_quote_depth > 0
                    if nxt == "(":
                        if double_quote_depth == 0:
                            # Unquoted $(...) unless it is an assignment RHS like X=$(...)
                            is_assignment = i > 0 and line[i - 1] == "="
                            if not is_assignment:
                                violations.append((line_no, "$(...)"))
                        paren_stack.append(double_quote_depth)
                        double_quote_depth = 0
                        i += 2
                        continue
                    # Variable expansion ${...} or $VAR / $@ / $* / $1
                    if nxt == "{":
                        end = line.find("}", i + 2)
                        token = line[i : end + 1] if end != -1 else line[i:]
                        if double_quote_depth == 0:
                            violations.append((line_no, token))
                        i = end + 1 if end != -1 else n
                        continue
                    if nxt.isalpha() or nxt == "_" or nxt in "@*#?0123456789":
                        m = re.match(r"\$(?:[A-Za-z_][A-Za-z0-9_]*|[@*#?0-9])", line[i:])
                        token = m.group(0) if m else line[i : i + 2]
                        # Allow $? / $# inside [[ ... ]] / [ ... ] numeric checks? Still safer quoted,
                        # except $? in arithmetic/if; check path/named vars specifically.
                        if double_quote_depth == 0 and token not in {"$?"}:
                            violations.append((line_no, token))
                        i += len(token)
                        continue
                if ch == ")" and paren_stack:
                    double_quote_depth = paren_stack.pop()
                    i += 1
                    continue
            i += 1
    return violations


def test_path_hygiene_config_files(repo_root: Path) -> None:
    """Config files must use relative paths and contain no absolute host paths."""
    checked_files = [
        repo_root / "docker-compose.yml",
        repo_root / "alembic.ini",
        repo_root / "docker" / "Dockerfile.api",
        repo_root / "pyproject.toml",
    ]
    if (repo_root / "Dockerfile.api").exists():
        checked_files.append(repo_root / "Dockerfile.api")

    workspace_tail = repo_root.name.lower()

    for path in checked_files:
        assert path.is_file(), f"Required M1 file missing: {path}"
        content = path.read_text(encoding="utf-8")
        lowered = content.lower()
        assert str(repo_root).lower() not in lowered, (
            f"Absolute workspace path found in {path.relative_to(repo_root)}"
        )
        for pattern in ABS_PATH_PATTERNS:
            match = pattern.search(content)
            assert match is None, (
                f"Absolute path pattern {match.group(0)!r} found in {path.relative_to(repo_root)}"
            )
        if path.name in {"alembic.ini", "pyproject.toml"}:
            match = EXTRA_HOST_PATH_PATTERN.search(content)
            assert match is None, (
                f"Absolute path pattern {match.group(0)!r} found in {path.relative_to(repo_root)}"
            )
        # Ensure workspace directory name with spaces is never embedded as a path
        assert f"/{workspace_tail}" not in lowered and f"\\{workspace_tail}" not in lowered, (
            f"Host workspace directory reference found in {path.relative_to(repo_root)}"
        )

    # Verify alembic.ini uses relative script_location
    alembic_cfg = configparser.ConfigParser()
    alembic_cfg.read(repo_root / "alembic.ini", encoding="utf-8")
    script_location = alembic_cfg.get("alembic", "script_location")
    assert not Path(script_location).is_absolute()
    assert script_location in {"alembic", "./alembic"}

    # Verify docker-compose.yml uses relative build contexts and bind mounts
    compose = yaml.safe_load((repo_root / "docker-compose.yml").read_text(encoding="utf-8"))
    services = compose.get("services", {})
    assert {"db", "redis", "api"}.issubset(services.keys())

    api_build = services["api"].get("build")
    if isinstance(api_build, dict):
        ctx = str(api_build.get("context", "."))
        assert not Path(ctx).is_absolute()
        dockerfile = str(api_build.get("dockerfile", ""))
        if dockerfile:
            assert not Path(dockerfile).is_absolute()

    for svc_name, svc in services.items():
        for vol in svc.get("volumes", []) or []:
            if isinstance(vol, str):
                assert not re.match(r"^[A-Za-z]:[\\/]", vol), (
                    f"Service {svc_name} volume {vol!r} must not use an absolute Windows host path"
                )
                if ":" in vol:
                    host_part = vol.split(":", 1)[0]
                    assert not host_part.startswith(("/", "\\")), (
                        f"Service {svc_name} volume {vol!r} must not use an absolute host path"
                    )
                    if "/" in host_part or "\\" in host_part or host_part.startswith("."):
                        assert host_part.startswith("./") or host_part == ".", (
                            f"Service {svc_name} volume {vol!r} must use a relative ./ path"
                        )
            elif isinstance(vol, dict):
                source = str(vol.get("source", ""))
                assert not re.match(r"^[A-Za-z]:[\\/]", source) and not source.startswith(
                    ("/", "\\")
                ), f"Service {svc_name} volume source {source!r} must not be an absolute host path"
                if (
                    vol.get("type") == "bind"
                    or "/" in source
                    or "\\" in source
                    or source.startswith(".")
                ):
                    assert source.startswith("./") or source == ".", (
                        f"Service {svc_name} volume source {source!r} must use a relative ./ path"
                    )


def test_run_tests_shell_script_quotes_expansions(repo_root: Path) -> None:
    """scripts/run_tests.sh must exist and quote all path/variable expansions."""
    script_path = repo_root / "scripts" / "run_tests.sh"
    assert script_path.is_file(), "scripts/run_tests.sh is missing"
    text = script_path.read_text(encoding="utf-8")
    assert "$" in text, "scripts/run_tests.sh should resolve script/repo paths cleanly"
    violations = _find_unquoted_shell_vars(text)
    assert not violations, f"Unquoted variable/command expansions in run_tests.sh: {violations}"


@pytest.mark.asyncio(loop_scope="session")
async def test_alembic_schema_and_pgvector_extension(db_conn: asyncpg.Connection) -> None:
    """Alembic upgrade head must enable pgvector and create organizations + users tables."""
    ext_row = await db_conn.fetchrow(
        "SELECT extname FROM pg_extension WHERE extname = 'vector'"
    )
    assert ext_row is not None, "pgvector extension ('vector') is not enabled"

    tables = await db_conn.fetch(
        """
        SELECT table_name
        FROM information_schema.tables
        WHERE table_schema = 'public'
        """
    )
    table_names = {row["table_name"] for row in tables}
    assert "organizations" in table_names
    assert "users" in table_names

    org_cols = {
        row["column_name"]
        for row in await db_conn.fetch(
            """
            SELECT column_name FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'organizations'
            """
        )
    }
    assert {"id", "name", "slug", "created_at"}.issubset(org_cols)

    user_cols = {
        row["column_name"]
        for row in await db_conn.fetch(
            """
            SELECT column_name FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'users'
            """
        )
    }
    assert {
        "id",
        "organization_id",
        "email",
        "hashed_password",
        "full_name",
        "role",
        "is_active",
        "created_at",
    }.issubset(user_cols)

    # Verify UNIQUE (organization_id, email) constraint or unique index exists on users
    unique_rows = await db_conn.fetch(
        """
        SELECT pg_get_indexdef(idx.indexrelid) AS index_def
        FROM pg_index idx
        JOIN pg_class tbl ON tbl.oid = idx.indrelid
        JOIN pg_namespace ns ON ns.oid = tbl.relnamespace
        WHERE ns.nspname = 'public' AND tbl.relname = 'users' AND idx.indisunique
        """
    )
    unique_defs = [r["index_def"].lower() for r in unique_rows]
    assert any("organization_id" in d and "email" in d for d in unique_defs), (
        f"Expected UNIQUE(organization_id, email) on users, found: {unique_defs}"
    )

    # Verify ON DELETE CASCADE FK from users.organization_id -> organizations.id
    fk_row = await db_conn.fetchrow(
        """
        SELECT confdeltype
        FROM pg_constraint c
        JOIN pg_class tbl ON tbl.oid = c.conrelid
        JOIN pg_class ref ON ref.oid = c.confrelid
        WHERE tbl.relname = 'users' AND ref.relname = 'organizations' AND c.contype = 'f'
        """
    )
    assert fk_row is not None and fk_row["confdeltype"] in ("c", b"c"), (
        "Expected ON DELETE CASCADE FK from users to organizations"
    )


@pytest.mark.asyncio(loop_scope="session")
async def test_health_endpoint_ok(client: httpx.AsyncClient) -> None:
    """GET /health returns 200 with ok status for database and redis."""
    resp = await client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "database": "ok", "redis": "ok"}
