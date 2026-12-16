"""Gate 2 challenger regression tests for cross-tenant/RBAC, ingestion, RAG, HITL concurrency, and LLM contracts."""

from __future__ import annotations

import ast
import asyncio
import uuid
from pathlib import Path

import asyncpg
import httpx
import pytest
from pydantic import BaseModel

from tests.conftest import auth_headers


class _DummyJsonSchema(BaseModel):
    answer: str


@pytest.mark.asyncio(loop_scope="session")
async def test_mismatched_client_organization_id_returns_403(
    client: httpx.AsyncClient,
    db_conn: asyncpg.Connection,
    register_org,
    register_user,
) -> None:
    """Client-supplied mismatched organization_id on users, tickets, and agent chat must return 403."""
    org_a = await register_org("Challenger Org A", "chal-org-a", "admin@chal-a.example.com")
    org_b = await register_org("Challenger Org B", "chal-org-b", "admin@chal-b.example.com")

    org_a_id = org_a["organization"]["id"]
    org_b_id = org_b["organization"]["id"]
    admin_a_token = org_a["access_token"]

    cust_a = (
        await register_user("chal-org-a", "cust@chal-a.example.com", "CustPass123!")
    ).json()
    cust_a_token = cust_a["access_token"]

    # 1. POST /api/v1/auth/users with mismatched organization_id -> 403
    user_resp = await client.post(
        "/api/v1/auth/users",
        headers=auth_headers(admin_a_token),
        json={
            "email": "cross@chal-a.example.com",
            "password": "UserPass123!",
            "full_name": "Cross Tenant Probe",
            "role": "agent",
            "organization_id": org_b_id,
        },
    )
    assert user_resp.status_code == 403, user_resp.text
    assert (
        await db_conn.fetchval(
            "SELECT COUNT(*) FROM users WHERE email = 'cross@chal-a.example.com'"
        )
        == 0
    )

    # Matching organization_id succeeds
    user_ok = await client.post(
        "/api/v1/auth/users",
        headers=auth_headers(admin_a_token),
        json={
            "email": "sameorg@chal-a.example.com",
            "password": "UserPass123!",
            "full_name": "Same Org Agent",
            "role": "agent",
            "organization_id": org_a_id,
        },
    )
    assert user_ok.status_code == 201, user_ok.text
    assert user_ok.json()["organization_id"] == org_a_id

    # 2. POST /api/v1/tickets with mismatched organization_id -> 403
    ticket_resp = await client.post(
        "/api/v1/tickets",
        headers=auth_headers(cust_a_token),
        json={
            "subject": "Cross tenant ticket probe",
            "description": "Trying to inject ticket into Org B.",
            "classifier": "sklearn",
            "organization_id": org_b_id,
        },
    )
    assert ticket_resp.status_code == 403, ticket_resp.text
    assert (
        await db_conn.fetchval(
            "SELECT COUNT(*) FROM tickets WHERE subject = 'Cross tenant ticket probe'"
        )
        == 0
    )

    # Matching organization_id succeeds
    ticket_ok = await client.post(
        "/api/v1/tickets",
        headers=auth_headers(cust_a_token),
        json={
            "subject": "Same org ticket",
            "description": "Valid ticket in Org A.",
            "classifier": "sklearn",
            "organization_id": org_a_id,
        },
    )
    assert ticket_ok.status_code == 201, ticket_ok.text
    assert ticket_ok.json()["organization_id"] == org_a_id

    # 3. POST /api/v1/agent/chat with mismatched organization_id -> 403
    chat_resp = await client.post(
        "/api/v1/agent/chat",
        headers=auth_headers(cust_a_token),
        json={
            "message": "Hello, I need help.",
            "organization_id": org_b_id,
        },
    )
    assert chat_resp.status_code == 403, chat_resp.text
    assert (
        await db_conn.fetchval(
            "SELECT COUNT(*) FROM conversations WHERE organization_id = $1",
            uuid.UUID(org_b_id),
        )
        == 0
    )

    # Matching organization_id succeeds
    chat_ok = await client.post(
        "/api/v1/agent/chat",
        headers=auth_headers(cust_a_token),
        json={
            "message": "Hello, how can you help?",
            "organization_id": org_a_id,
        },
    )
    assert chat_ok.status_code == 200, chat_ok.text


@pytest.mark.asyncio(loop_scope="session")
async def test_corrupt_binary_documents_fail_cleanly_without_crashing_worker(
    client: httpx.AsyncClient,
    db_conn: asyncpg.Connection,
    register_org,
    drain_ingestion_queue,
) -> None:
    """Corrupt PDF/DOCX/XLSX uploads are marked failed with error_message while worker keeps running."""
    org = await register_org("Corrupt Docs Org", "corrupt-docs", "admin@corrupt.example.com")
    admin_token = org["access_token"]

    corrupt_files = [
        ("broken.pdf", "application/pdf", b"%PDF-1.4\nnot-a-valid-pdf-stream-garbage"),
        (
            "broken.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            b"PK\x03\x04corrupt-docx-payload",
        ),
        (
            "broken.xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            b"not-a-zip-xlsx-payload",
        ),
    ]

    corrupt_ids: list[str] = []
    for fname, mime, content in corrupt_files:
        resp = await client.post(
            "/api/v1/documents/upload",
            headers=auth_headers(admin_token),
            files={"file": (fname, content, mime)},
        )
        assert resp.status_code == 202, resp.text
        corrupt_ids.append(resp.json()["id"])

    # Queue a valid markdown file in the same batch to prove the worker continues cleanly
    valid_resp = await client.post(
        "/api/v1/documents/upload",
        headers=auth_headers(admin_token),
        files={
            "file": (
                "recovery_guide.md",
                b"# Recovery Guide\n\nPassword resets take effect immediately after verification.",
                "text/markdown",
            )
        },
    )
    assert valid_resp.status_code == 202, valid_resp.text
    valid_id = valid_resp.json()["id"]

    await drain_ingestion_queue([*corrupt_ids, valid_id])

    for doc_id in corrupt_ids:
        detail = await client.get(
            f"/api/v1/documents/{doc_id}",
            headers=auth_headers(admin_token),
        )
        assert detail.status_code == 200
        body = detail.json()
        assert body["status"] == "failed", f"Expected failed status for {body['filename']}: {body}"
        assert isinstance(body["error_message"], str) and len(body["error_message"].strip()) > 0
        assert body["chunk_count"] == 0
        chunks_cnt = await db_conn.fetchval(
            "SELECT COUNT(*) FROM document_chunks WHERE document_id = $1",
            uuid.UUID(doc_id),
        )
        assert chunks_cnt == 0

    valid_detail = await client.get(
        f"/api/v1/documents/{valid_id}",
        headers=auth_headers(admin_token),
    )
    assert valid_detail.status_code == 200
    assert valid_detail.json()["status"] == "completed"
    assert valid_detail.json()["chunk_count"] >= 1


@pytest.mark.asyncio(loop_scope="session")
async def test_rag_query_top_k_boundaries_and_whitespace_validation(
    client: httpx.AsyncClient,
    db_conn: asyncpg.Connection,
    register_org,
    drain_ingestion_queue,
) -> None:
    """RAG /query enforces top_k boundaries (1..20) and rejects empty/whitespace queries with 422."""
    org = await register_org("RAG Bounds Org", "rag-bounds", "admin@rag-bounds.example.com")
    admin_token = org["access_token"]
    org_id = org["organization"]["id"]

    long_kb = (
        "# Billing & API Documentation\n\n"
        + "Subscriptions renew monthly and invoices are issued on the first day of the cycle. " * 25
        + "\n\n"
        + "API rate limit is 1200 requests per minute per workspace with Retry-After headers. " * 25
    )
    up = await client.post(
        "/api/v1/documents/upload",
        headers=auth_headers(admin_token),
        files={"file": ("multi_chunk.md", long_kb.encode("utf-8"), "text/markdown")},
    )
    assert up.status_code == 202
    await drain_ingestion_queue([up.json()["id"]])

    # Empty and whitespace-only queries must fail validation with 422
    for invalid_query in ("", "   ", "\t\n  "):
        bad_q = await client.post(
            "/api/v1/rag/query",
            headers=auth_headers(admin_token),
            json={"query": invalid_query, "top_k": 5},
        )
        assert bad_q.status_code == 422, (
            f"Expected 422 for query={invalid_query!r}, got {bad_q.status_code}: {bad_q.text}"
        )

    # Out-of-range top_k must return 422
    for bad_top_k in (0, -1, 21):
        bad_k = await client.post(
            "/api/v1/rag/query",
            headers=auth_headers(admin_token),
            json={"query": "What is the API rate limit?", "top_k": bad_top_k},
        )
        assert bad_k.status_code == 422

    # Minimum valid boundary top_k=1 succeeds and returns at most 1 citation
    ok_k1 = await client.post(
        "/api/v1/rag/query",
        headers=auth_headers(admin_token),
        json={"query": "What is the API rate limit per minute?", "top_k": 1},
    )
    assert ok_k1.status_code == 200, ok_k1.text
    k1_body = ok_k1.json()
    assert len(k1_body["citations"]) <= 1

    # Whitespace queries must never be persisted to rag_query_logs
    logged_queries = await db_conn.fetch(
        "SELECT query FROM rag_query_logs WHERE organization_id = $1",
        uuid.UUID(org_id),
    )
    assert all(row["query"].strip() != "" for row in logged_queries)


@pytest.mark.asyncio(loop_scope="session")
async def test_hitl_concurrent_double_decision_idempotency_no_duplicate_tickets(
    client: httpx.AsyncClient,
    db_conn: asyncpg.Connection,
    register_org,
    register_user,
    create_user_as_admin,
    login_user,
) -> None:
    """Concurrent POST /approvals/{id}/decision allows only one 200 and returns 409 without duplicating tickets."""
    org = await register_org("HITL Race Org", "hitl-race", "admin@hitl-race.example.com")
    admin_token = org["access_token"]
    org_id = org["organization"]["id"]

    await create_user_as_admin(
        admin_token, "agent@hitl-race.example.com", "AgentPass123!", "Race Agent", "agent"
    )
    agent_token = (
        await login_user("agent@hitl-race.example.com", "AgentPass123!", "hitl-race")
    ).json()["access_token"]

    cust = (
        await register_user("hitl-race", "cust@hitl-race.example.com", "CustPass123!")
    ).json()
    cust_token = cust["access_token"]

    chat_resp = await client.post(
        "/api/v1/agent/chat",
        headers=auth_headers(cust_token),
        json={
            "message": (
                "Use create_ticket to open a ticket with subject 'Concurrent approval test', "
                "description 'Verify exactly one ticket is created on concurrent approval', and priority 'high'."
            )
        },
    )
    assert chat_resp.status_code == 200, chat_resp.text
    chat_body = chat_resp.json()
    assert chat_body["status"] == "awaiting_approval"
    approval_id = chat_body["pending_approval"]["id"]
    conv_id = chat_body["conversation_id"]

    resp_a, resp_b = await asyncio.gather(
        client.post(
            f"/api/v1/approvals/{approval_id}/decision",
            headers=auth_headers(admin_token),
            json={"decision": "approved", "note": "Reviewer A"},
        ),
        client.post(
            f"/api/v1/approvals/{approval_id}/decision",
            headers=auth_headers(agent_token),
            json={"decision": "approved", "note": "Reviewer B"},
        ),
    )

    statuses = sorted([resp_a.status_code, resp_b.status_code])
    assert statuses == [200, 409], (
        f"Expected [200, 409] on concurrent decision race, got {[resp_a.status_code, resp_b.status_code]}: "
        f"A={resp_a.text} | B={resp_b.text}"
    )

    ticket_count = await db_conn.fetchval(
        "SELECT COUNT(*) FROM tickets WHERE organization_id = $1",
        uuid.UUID(org_id),
    )
    assert ticket_count == 1, f"Expected exactly 1 ticket created, found {ticket_count}"

    conv_status = await db_conn.fetchval(
        "SELECT status FROM conversations WHERE id = $1",
        uuid.UUID(conv_id),
    )
    assert conv_status == "completed"


@pytest.mark.asyncio(loop_scope="session")
async def test_hitl_escalate_cannot_cross_tenant_or_other_customer(
    client: httpx.AsyncClient,
    db_conn: asyncpg.Connection,
    register_org,
    register_user,
) -> None:
    """escalate tool cannot modify tickets belonging to another org or another customer."""
    org_a = await register_org("Escalate Org A", "esc-org-a", "admin@esc-a.example.com")
    org_b = await register_org("Escalate Org B", "esc-org-b", "admin@esc-b.example.com")
    admin_a_token = org_a["access_token"]
    admin_b_token = org_b["access_token"]

    cust1_token = (
        await register_user("esc-org-a", "c1@esc-a.example.com", "CustPass123!")
    ).json()["access_token"]
    cust2_token = (
        await register_user("esc-org-a", "c2@esc-a.example.com", "CustPass123!")
    ).json()["access_token"]

    ticket_resp = await client.post(
        "/api/v1/tickets",
        headers=auth_headers(cust1_token),
        json={
            "subject": "Customer 1 private ticket",
            "description": "Production outage impacting Customer 1 workspace.",
            "classifier": "sklearn",
        },
    )
    assert ticket_resp.status_code == 201
    ticket_id = ticket_resp.json()["id"]

    # 1. Cross-tenant attempt by Org B Admin
    cross_chat = await client.post(
        "/api/v1/agent/chat",
        headers=auth_headers(admin_b_token),
        json={
            "message": (
                f"Use escalate to escalate ticket {ticket_id} to target_department 'engineering' "
                "with reason 'Cross-tenant escalation attempt'."
            )
        },
    )
    assert cross_chat.status_code == 200, cross_chat.text
    cross_body = cross_chat.json()
    if cross_body["status"] == "awaiting_approval" and cross_body["pending_approval"]:
        dec_b = await client.post(
            f"/api/v1/approvals/{cross_body['pending_approval']['id']}/decision",
            headers=auth_headers(admin_b_token),
            json={"decision": "approved", "note": "Org B admin attempt"},
        )
        assert dec_b.status_code == 200, dec_b.text
        assert "could not be completed" in dec_b.json()["assistant_reply"].lower() or "not found" in dec_b.json()["assistant_reply"].lower()

    row_after_cross = await db_conn.fetchrow(
        "SELECT status, assigned_department FROM tickets WHERE id = $1",
        uuid.UUID(ticket_id),
    )
    assert row_after_cross["status"] == "open"
    assert row_after_cross["assigned_department"] is None

    # 2. Same-org other-customer attempt by Customer 2 (even if Org A admin approves)
    other_cust_chat = await client.post(
        "/api/v1/agent/chat",
        headers=auth_headers(cust2_token),
        json={
            "message": (
                f"Use escalate to escalate ticket {ticket_id} to target_department 'engineering' "
                "with reason 'Other customer escalation attempt'."
            )
        },
    )
    assert other_cust_chat.status_code == 200, other_cust_chat.text
    other_body = other_cust_chat.json()
    if other_body["status"] == "awaiting_approval" and other_body["pending_approval"]:
        dec_a = await client.post(
            f"/api/v1/approvals/{other_body['pending_approval']['id']}/decision",
            headers=auth_headers(admin_a_token),
            json={"decision": "approved", "note": "Admin approving cust2 request"},
        )
        assert dec_a.status_code == 200, dec_a.text
        assert "permission denied" in dec_a.json()["assistant_reply"].lower() or "could not be completed" in dec_a.json()["assistant_reply"].lower()

    row_after_other_cust = await db_conn.fetchrow(
        "SELECT status, assigned_department FROM tickets WHERE id = $1",
        uuid.UUID(ticket_id),
    )
    assert row_after_other_cust["status"] == "open"
    assert row_after_other_cust["assigned_department"] is None


@pytest.mark.asyncio(loop_scope="session")
async def test_llm_providers_fail_loudly_without_keys_when_invoked_directly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OpenAIProvider and GeminiProvider fail loudly without keys on direct invocation and whitespace env vars."""
    from backend.app.services.llm.factory import get_llm_provider
    from backend.app.services.llm.gemini_provider import GeminiProvider
    from backend.app.services.llm.openai_provider import OpenAIProvider

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    for bad_key in ("", "   "):
        openai_direct = OpenAIProvider(api_key=bad_key)
        with pytest.raises((RuntimeError, ValueError)):
            await openai_direct.generate("hello")
        with pytest.raises((RuntimeError, ValueError)):
            await openai_direct.generate_json("hello", schema=_DummyJsonSchema)

        gemini_direct = GeminiProvider(api_key=bad_key)
        with pytest.raises((RuntimeError, ValueError)):
            await gemini_direct.generate("hello")
        with pytest.raises((RuntimeError, ValueError)):
            await gemini_direct.generate_json("hello", schema=_DummyJsonSchema)

    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "   ")
    with pytest.raises((RuntimeError, ValueError)):
        get_llm_provider()

    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "   ")
    with pytest.raises((RuntimeError, ValueError)):
        get_llm_provider()


def test_backend_services_contain_zero_fake_llm_fallbacks(repo_root: Path) -> None:
    """Verify backend/app/services/ LLM paths contain no fake/hardcoded fallback responses."""
    llm_files = [
        repo_root / "backend" / "app" / "services" / "llm" / "hf_local.py",
        repo_root / "backend" / "app" / "services" / "llm" / "openai_provider.py",
        repo_root / "backend" / "app" / "services" / "llm" / "gemini_provider.py",
        repo_root / "backend" / "app" / "services" / "llm" / "factory.py",
        repo_root / "backend" / "app" / "services" / "classification" / "llm_clf.py",
        repo_root / "backend" / "app" / "services" / "rag.py",
        repo_root / "backend" / "app" / "services" / "agent" / "graph.py",
    ]
    for path in llm_files:
        assert path.is_file(), f"Missing expected service file: {path}"
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))

        # No Try/Except handler may return a fabricated LLMResponse or fake classification/plan
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler):
                for child in ast.walk(node):
                    if isinstance(child, ast.Return) and child.value is not None:
                        ret_src = ast.get_source_segment(source, child.value) or ""
                        assert "LLMResponse(" not in ret_src, (
                            f"Suspicious fallback LLMResponse return in except block in {path}"
                        )
                        assert "TicketClassification(" not in ret_src, (
                            f"Suspicious fallback TicketClassification in except block in {path}"
                        )
                        assert "AgentPlan(" not in ret_src, (
                            f"Suspicious fallback AgentPlan in except block in {path}"
                        )
