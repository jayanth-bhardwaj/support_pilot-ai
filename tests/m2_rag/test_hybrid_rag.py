"""M2 black-box tests for hybrid pgvector+FTS RAG, citations, refusal, and usage logging."""

from __future__ import annotations

import uuid

import asyncpg
import httpx
import pytest

from tests.conftest import auth_headers


@pytest.mark.asyncio(loop_scope="session")
async def test_hybrid_rag_grounded_citations_refusal_and_db_logs(
    client: httpx.AsyncClient,
    db_conn: asyncpg.Connection,
    register_org,
    register_user,
    drain_ingestion_queue,
) -> None:
    """Hybrid RAG returns grounded answers with exact citations, refuses out-of-scope, and logs usage."""
    org_data = await register_org("RAG Org", "rag-org", "admin@rag.example.com")
    admin_token = org_data["access_token"]
    org_id = org_data["organization"]["id"]

    cust_resp = await register_user("rag-org", "cust@rag.example.com", "CustPass123!")
    assert cust_resp.status_code == 201
    cust_token = cust_resp.json()["access_token"]

    kb_docs = [
        (
            "billing_refund_policy.md",
            (
                "# Billing and Refund Policy\n\n"
                "Customers are eligible for a 100% full refund within 30 calendar days "
                "of their initial subscription invoice date.\n"
                "Approved refunds are credited back to the original payment method within "
                "5 business days. Refund requests exceeding $500 require finance approval.\n"
            ),
        ),
        (
            "sso_setup_faq.md",
            (
                "# Enterprise SSO Setup FAQ\n\n"
                "SupportPilot supports SAML 2.0 Single Sign-On with Okta and Azure AD.\n"
                "To configure SSO, upload your IdP XML metadata in Organization Settings -> "
                "Security and set the ACS URL to https://auth.supportpilot.example.com/sso/acs.\n"
            ),
        ),
        (
            "api_rate_limits.md",
            (
                "# API Rate Limits\n\n"
                "Standard workspaces allow 1,200 API requests per minute per organization.\n"
                "Exceeding this limit returns HTTP 429 Too Many Requests with a Retry-After header.\n"
            ),
        ),
    ]

    uploaded_by_name: dict[str, str] = {}
    for fname, content in kb_docs:
        up = await client.post(
            "/api/v1/documents/upload",
            headers=auth_headers(admin_token),
            files={"file": (fname, content.encode("utf-8"), "text/markdown")},
        )
        assert up.status_code == 202, up.text
        uploaded_by_name[fname] = up.json()["id"]

    await drain_ingestion_queue(list(uploaded_by_name.values()))

    # 1. In-scope query as customer -> grounded answer + exact citations
    in_scope_resp = await client.post(
        "/api/v1/rag/query",
        headers=auth_headers(cust_token),
        json={
            "query": "Within how many days can customers get a full refund and how many business days does processing take?",
            "top_k": 5,
        },
    )
    assert in_scope_resp.status_code == 200, in_scope_resp.text
    rag_body = in_scope_resp.json()

    assert rag_body["refused"] is False
    assert isinstance(rag_body["answer"], str) and len(rag_body["answer"].strip()) > 0
    assert rag_body["latency_ms"] > 0

    citations = rag_body["citations"]
    assert isinstance(citations, list) and 1 <= len(citations) <= 5

    cited_filenames = {c["filename"] for c in citations}
    assert "billing_refund_policy.md" in cited_filenames

    refund_citation = next(c for c in citations if c["filename"] == "billing_refund_policy.md")
    assert refund_citation["document_id"] == uploaded_by_name["billing_refund_policy.md"]
    assert isinstance(refund_citation["chunk_index"], int) and refund_citation["chunk_index"] >= 0
    assert len(refund_citation["excerpt"].strip()) > 0
    assert 0.38 <= refund_citation["score"] <= 1.0

    # Verify chunk_id exists in PostgreSQL
    chunk_exists = await db_conn.fetchval(
        "SELECT COUNT(*) FROM document_chunks WHERE id = $1 AND document_id = $2",
        uuid.UUID(refund_citation["chunk_id"]),
        uuid.UUID(refund_citation["document_id"]),
    )
    assert chunk_exists == 1

    # Answer should reflect grounded numbers from the refund policy
    answer_lower = rag_body["answer"].lower()
    assert "30" in answer_lower or "5" in answer_lower or "refund" in answer_lower

    # 2. Out-of-scope query -> refused=True, citations=[], explicit refusal answer
    oos_resp = await client.post(
        "/api/v1/rag/query",
        headers=auth_headers(cust_token),
        json={
            "query": "What is the optimal oven temperature for baking sourdough croissants in Antarctica?",
            "top_k": 5,
        },
    )
    assert oos_resp.status_code == 200, oos_resp.text
    oos_body = oos_resp.json()
    assert oos_body["refused"] is True
    assert oos_body["citations"] == []
    assert isinstance(oos_body["answer"], str) and len(oos_body["answer"].strip()) > 0

    # 3. Verify rag_query_logs & llm_usage_logs (feature="rag") persisted in PostgreSQL
    query_logs = await db_conn.fetch(
        """
        SELECT query, refused, citations_json, top_score, latency_ms
        FROM rag_query_logs
        WHERE organization_id = $1
        ORDER BY created_at ASC
        """,
        uuid.UUID(org_id),
    )
    assert len(query_logs) >= 2
    assert any(not row["refused"] and row["top_score"] is not None for row in query_logs)
    assert any(row["refused"] for row in query_logs)

    usage_logs = await db_conn.fetch(
        """
        SELECT feature, provider, model, prompt_tokens, completion_tokens, total_tokens, latency_ms
        FROM llm_usage_logs
        WHERE organization_id = $1 AND feature = 'rag'
        """,
        uuid.UUID(org_id),
    )
    assert len(usage_logs) >= 1
    for u in usage_logs:
        assert u["prompt_tokens"] > 0
        assert u["completion_tokens"] > 0
        assert u["total_tokens"] == u["prompt_tokens"] + u["completion_tokens"]
        assert u["latency_ms"] > 0
