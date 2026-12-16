"""M2 black-box tests for strict multi-tenant document and RAG isolation."""

from __future__ import annotations

import uuid

import asyncpg
import httpx
import pytest

from tests.conftest import auth_headers


@pytest.mark.asyncio(loop_scope="session")
async def test_cross_tenant_document_and_rag_isolation(
    client: httpx.AsyncClient,
    db_conn: asyncpg.Connection,
    register_org,
    create_user_as_admin,
    login_user,
    drain_ingestion_queue,
) -> None:
    """Org B cannot list/get/delete Org A documents or retrieve Org A knowledge via RAG."""
    org_a = await register_org("Secret Org A", "secret-a", "admin@secret-a.example.com")
    org_b = await register_org("Other Org B", "other-b", "admin@other-b.example.com")
    token_a = org_a["access_token"]
    token_b_admin = org_b["access_token"]

    await create_user_as_admin(
        token_b_admin, "agent@other-b.example.com", "AgentPass123!", "Org B Agent", "agent"
    )
    token_b_agent = (
        await login_user("agent@other-b.example.com", "AgentPass123!", "other-b")
    ).json()["access_token"]

    # Org A uploads secret failover runbook
    secret_content = (
        "# Project Zephyr-9942 Runbook\n\n"
        "The Project Zephyr-9942 emergency failover endpoint is vault-alpha.internal "
        "on TCP port 9443 with backup verification code ZPH-4481.\n"
    )
    up_a = await client.post(
        "/api/v1/documents/upload",
        headers=auth_headers(token_a),
        files={"file": ("zephyr_runbook.md", secret_content.encode("utf-8"), "text/markdown")},
    )
    assert up_a.status_code == 202, up_a.text
    doc_a_id = up_a.json()["id"]

    # Org B uploads its own unrelated onboarding doc
    org_b_content = (
        "# Org B Welcome Handbook\n\n"
        "Org B customer support hours are Monday through Friday, 9 AM to 5 PM Eastern Time.\n"
    )
    up_b = await client.post(
        "/api/v1/documents/upload",
        headers=auth_headers(token_b_admin),
        files={"file": ("org_b_handbook.md", org_b_content.encode("utf-8"), "text/markdown")},
    )
    assert up_b.status_code == 202, up_b.text
    doc_b_id = up_b.json()["id"]

    await drain_ingestion_queue([doc_a_id, doc_b_id])

    # Org B admin & agent cannot see or delete Org A's document (404)
    for b_token in (token_b_admin, token_b_agent):
        list_b = await client.get("/api/v1/documents", headers=auth_headers(b_token))
        assert list_b.status_code == 200
        listed_ids = {d["id"] for d in list_b.json()}
        assert doc_b_id in listed_ids
        assert doc_a_id not in listed_ids

        get_cross = await client.get(
            f"/api/v1/documents/{doc_a_id}", headers=auth_headers(b_token)
        )
        assert get_cross.status_code == 404

    del_cross = await client.delete(
        f"/api/v1/documents/{doc_a_id}", headers=auth_headers(token_b_admin)
    )
    assert del_cross.status_code == 404

    # Verify Org A's doc was untouched
    still_exists = await db_conn.fetchval(
        "SELECT COUNT(*) FROM documents WHERE id = $1", uuid.UUID(doc_a_id)
    )
    assert still_exists == 1

    # Org B querying about Org A's secret gets refused=True and citations=[] with zero leakage
    rag_b = await client.post(
        "/api/v1/rag/query",
        headers=auth_headers(token_b_admin),
        json={
            "query": "What is the Project Zephyr-9942 emergency failover endpoint and TCP port?",
            "top_k": 5,
        },
    )
    assert rag_b.status_code == 200, rag_b.text
    rag_b_body = rag_b.json()
    assert rag_b_body["refused"] is True
    assert rag_b_body["citations"] == []
    answer_b_lower = rag_b_body["answer"].lower()
    assert "vault-alpha.internal" not in answer_b_lower
    assert "9443" not in answer_b_lower
    assert "zph-4481" not in answer_b_lower

    # Confirm Org A CAN retrieve its own secret document
    rag_a = await client.post(
        "/api/v1/rag/query",
        headers=auth_headers(token_a),
        json={
            "query": "What is the Project Zephyr-9942 emergency failover endpoint and TCP port?",
            "top_k": 5,
        },
    )
    assert rag_a.status_code == 200, rag_a.text
    rag_a_body = rag_a.json()
    assert rag_a_body["refused"] is False
    assert any(c["document_id"] == doc_a_id for c in rag_a_body["citations"])
