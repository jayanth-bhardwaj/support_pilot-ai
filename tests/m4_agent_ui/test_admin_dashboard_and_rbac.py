"""M4 black-box tests for Admin Dashboard RBAC, real PostgreSQL metrics, and tenant isolation."""

from __future__ import annotations

import uuid

import asyncpg
import httpx
import pytest

from tests.conftest import auth_headers


@pytest.mark.asyncio(loop_scope="session")
async def test_admin_dashboard_rbac(
    client: httpx.AsyncClient,
    register_org,
    register_user,
    create_user_as_admin,
    login_user,
) -> None:
    """GET /api/v1/admin/dashboard is admin-only (403 for agent/customer, 401 unauth)."""
    org = await register_org("Dash RBAC", "dash-rbac", "admin@dash-rbac.example.com")
    admin_token = org["access_token"]

    await create_user_as_admin(
        admin_token, "agent@dash-rbac.example.com", "AgentPass123!", "Agent User", "agent"
    )
    agent_token = (
        await login_user("agent@dash-rbac.example.com", "AgentPass123!", "dash-rbac")
    ).json()["access_token"]
    cust_token = (
        await register_user("dash-rbac", "cust@dash-rbac.example.com", "CustPass123!")
    ).json()["access_token"]

    assert (await client.get("/api/v1/admin/dashboard")).status_code == 401
    assert (
        await client.get("/api/v1/admin/dashboard", headers=auth_headers(agent_token))
    ).status_code == 403
    assert (
        await client.get("/api/v1/admin/dashboard", headers=auth_headers(cust_token))
    ).status_code == 403

    ok = await client.get("/api/v1/admin/dashboard", headers=auth_headers(admin_token))
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["organization_id"] == org["organization"]["id"]
    assert body["total_conversations"] == 0
    assert body["tickets_generated"] == 0
    assert body["top_questions"] == []
    assert body["unresolved_queries"] == []
    assert body["unresolved_query_count"] == 0
    assert body["average_latency_ms"] == 0.0
    assert body["token_usage"]["total_tokens"] == 0


@pytest.mark.asyncio(loop_scope="session")
async def test_admin_dashboard_postgresql_metrics_and_tenant_isolation(
    client: httpx.AsyncClient,
    db_conn: asyncpg.Connection,
    register_org,
    register_user,
    drain_ingestion_queue,
) -> None:
    """Admin dashboard computes accurate tenant-isolated metrics from PostgreSQL."""
    org_a = await register_org("Metrics A", "metrics-a", "admin@metrics-a.example.com")
    org_b = await register_org("Metrics B", "metrics-b", "admin@metrics-b.example.com")
    admin_a = org_a["access_token"]
    admin_b = org_b["access_token"]
    org_a_id = org_a["organization"]["id"]
    org_b_id = org_b["organization"]["id"]

    cust_a = (
        await register_user("metrics-a", "cust@metrics-a.example.com", "CustPass123!")
    ).json()["access_token"]
    cust_b = (
        await register_user("metrics-b", "cust@metrics-b.example.com", "CustPass123!")
    ).json()["access_token"]

    # Org A: upload & ingest KB doc
    up_a = await client.post(
        "/api/v1/documents/upload",
        headers=auth_headers(admin_a),
        files={
            "file": (
                "shipping_policy.md",
                (
                    "# Express Shipping Policy\n\n"
                    "Standard domestic shipping takes 3 business days and express overnight "
                    "delivery costs $25 flat rate.\n"
                ).encode("utf-8"),
                "text/markdown",
            )
        },
    )
    assert up_a.status_code == 202
    await drain_ingestion_queue([up_a.json()["id"]])

    # Org A: 2 repeated in-scope RAG queries + 1 out-of-scope query
    repeated_q = "How much does express overnight shipping cost and how many days does standard take?"
    for _ in range(2):
        r = await client.post(
            "/api/v1/rag/query",
            headers=auth_headers(cust_a),
            json={"query": repeated_q, "top_k": 5},
        )
        assert r.status_code == 200 and r.json()["refused"] is False

    oos_q_a = "What is the volcanic composition of Europa ice moons in 2099?"
    r_oos_a = await client.post(
        "/api/v1/rag/query",
        headers=auth_headers(cust_a),
        json={"query": oos_q_a, "top_k": 5},
    )
    assert r_oos_a.status_code == 200 and r_oos_a.json()["refused"] is True

    # Org A: 2 tickets (1 sklearn, 1 llm) + 1 agent conversation
    for clf in ("sklearn", "llm"):
        tr = await client.post(
            "/api/v1/tickets",
            headers=auth_headers(cust_a),
            json={
                "subject": f"Org A Ticket ({clf})",
                "description": "Billing invoice PDF download fails on Chrome.",
                "classifier": clf,
            },
        )
        assert tr.status_code == 201

    conv_a = await client.post(
        "/api/v1/agent/chat",
        headers=auth_headers(cust_a),
        json={"message": "Search docs for express overnight shipping rate."},
    )
    assert conv_a.status_code == 200

    # Org B: separate activity (1 ticket, 2 conversations, 1 out-of-scope RAG query)
    tr_b = await client.post(
        "/api/v1/tickets",
        headers=auth_headers(cust_b),
        json={
            "subject": "Org B Ticket",
            "description": "Need password reset link.",
            "classifier": "sklearn",
        },
    )
    assert tr_b.status_code == 201

    for idx in range(2):
        cb = await client.post(
            "/api/v1/agent/chat",
            headers=auth_headers(cust_b),
            json={"message": f"Org B conversation {idx} hello"},
        )
        assert cb.status_code == 200

    oos_q_b = "Org B unrelated recipe for baked alaska meringue"
    r_oos_b = await client.post(
        "/api/v1/rag/query",
        headers=auth_headers(cust_b),
        json={"query": oos_q_b, "top_k": 5},
    )
    assert r_oos_b.status_code == 200 and r_oos_b.json()["refused"] is True

    # Verify Org A Dashboard matches PostgreSQL aggregates strictly for Org A
    dash_a_resp = await client.get("/api/v1/admin/dashboard", headers=auth_headers(admin_a))
    assert dash_a_resp.status_code == 200, dash_a_resp.text
    dash_a = dash_a_resp.json()

    assert dash_a["organization_id"] == org_a_id
    assert dash_a["total_conversations"] == 1
    assert dash_a["tickets_generated"] == 2

    top_q_map = {item["query"]: item["count"] for item in dash_a["top_questions"]}
    assert top_q_map.get(repeated_q) == 2
    assert oos_q_b not in top_q_map

    assert dash_a["unresolved_query_count"] == 1
    assert len(dash_a["unresolved_queries"]) == 1
    assert dash_a["unresolved_queries"][0]["query"] == oos_q_a

    pg_rag_a = await db_conn.fetchrow(
        """
        SELECT COUNT(*) AS total,
               COUNT(*) FILTER (WHERE NOT refused) AS grounded,
               COUNT(*) FILTER (WHERE refused) AS refused_cnt,
               AVG(top_score) FILTER (WHERE top_score IS NOT NULL) AS avg_top_score,
               COALESCE(AVG(latency_ms), 0.0) AS avg_latency_ms
        FROM rag_query_logs
        WHERE organization_id = $1
        """,
        uuid.UUID(org_a_id),
    )
    assert pg_rag_a["total"] >= 3
    assert pg_rag_a["refused_cnt"] == 1

    quality = dash_a["ai_answer_quality"]
    expected_grounded_rate = pg_rag_a["grounded"] / pg_rag_a["total"]
    expected_refusal_rate = pg_rag_a["refused_cnt"] / pg_rag_a["total"]
    assert abs(quality["grounded_rate"] - expected_grounded_rate) < 1e-4
    assert abs(quality["refusal_rate"] - expected_refusal_rate) < 1e-4
    assert quality["avg_top_score"] is not None
    assert abs(quality["avg_top_score"] - pg_rag_a["avg_top_score"]) < 1e-4
    assert dash_a["average_latency_ms"] > 0
    assert abs(dash_a["average_latency_ms"] - pg_rag_a["avg_latency_ms"]) < 1e-2

    # Cross-check token_usage against llm_usage_logs in PostgreSQL
    pg_usage_a = await db_conn.fetchrow(
        """
        SELECT COALESCE(SUM(prompt_tokens), 0) AS p,
               COALESCE(SUM(completion_tokens), 0) AS c,
               COALESCE(SUM(total_tokens), 0) AS t,
               COALESCE(SUM(estimated_cost_usd), 0.0) AS cost
        FROM llm_usage_logs
        WHERE organization_id = $1
        """,
        uuid.UUID(org_a_id),
    )
    tu_a = dash_a["token_usage"]
    assert tu_a["prompt_tokens"] == pg_usage_a["p"] and tu_a["prompt_tokens"] > 0
    assert tu_a["completion_tokens"] == pg_usage_a["c"] and tu_a["completion_tokens"] > 0
    assert tu_a["total_tokens"] == pg_usage_a["t"]
    assert abs(tu_a["estimated_cost_usd"] - pg_usage_a["cost"]) < 1e-6

    # Verify Org B Dashboard is strictly isolated
    dash_b_resp = await client.get("/api/v1/admin/dashboard", headers=auth_headers(admin_b))
    assert dash_b_resp.status_code == 200, dash_b_resp.text
    dash_b = dash_b_resp.json()
    assert dash_b["organization_id"] == org_b_id
    assert dash_b["total_conversations"] == 2
    assert dash_b["tickets_generated"] == 1
    assert dash_b["unresolved_query_count"] == 1
    assert dash_b["unresolved_queries"][0]["query"] == oos_q_b
    assert all(q["query"] != repeated_q for q in dash_b["top_questions"])
