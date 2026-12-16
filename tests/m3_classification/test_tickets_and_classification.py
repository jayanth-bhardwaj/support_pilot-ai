"""M3 black-box tests for ticket CRUD, sklearn/LLM classification, RBAC, and tenant isolation."""

from __future__ import annotations

import uuid

import asyncpg
import httpx
import pytest

from tests.conftest import auth_headers

CATEGORIES = {
    "billing",
    "technical_bug",
    "account_access",
    "feature_request",
    "security_privacy",
    "onboarding_usage",
}
PRIORITIES = {"low", "medium", "high", "urgent"}
SENTIMENTS = {"positive", "neutral", "negative", "frustrated"}
INTENTS = {
    "refund_request",
    "bug_report",
    "password_reset",
    "how_to_question",
    "plan_upgrade",
    "incident_escalation",
    "data_export",
}
DEPARTMENTS = {
    "billing_support",
    "engineering",
    "identity_access",
    "product",
    "security_ops",
    "customer_success",
}


def _assert_valid_taxonomy(payload: dict) -> None:
    assert payload["category"] in CATEGORIES
    assert payload["priority"] in PRIORITIES
    assert payload["sentiment"] in SENTIMENTS
    assert payload["intent"] in INTENTS
    assert payload["department"] in DEPARTMENTS
    assert isinstance(payload["summary"], str) and len(payload["summary"].strip()) > 0


@pytest.mark.asyncio(loop_scope="session")
async def test_create_and_classify_tickets_sklearn_and_llm(
    client: httpx.AsyncClient,
    db_conn: asyncpg.Connection,
    register_org,
    register_user,
) -> None:
    """Tickets and /classify work for both sklearn and real local HF LLM with DB persistence."""
    org = await register_org("Ticket Org", "ticket-org", "admin@ticket.example.com")
    org_id = org["organization"]["id"]

    cust_resp = await register_user("ticket-org", "cust@ticket.example.com", "CustPass123!")
    assert cust_resp.status_code == 201
    cust_token = cust_resp.json()["access_token"]
    cust_id = cust_resp.json()["user"]["id"]

    # 1. POST /api/v1/tickets with classifier="sklearn"
    sklearn_create = await client.post(
        "/api/v1/tickets",
        headers=auth_headers(cust_token),
        json={
            "subject": "Double charge on monthly invoice",
            "description": "We were billed twice for our Pro subscription today and need a refund.",
            "classifier": "sklearn",
        },
    )
    assert sklearn_create.status_code == 201, sklearn_create.text
    t_sk = sklearn_create.json()
    _assert_valid_taxonomy(t_sk)
    assert t_sk["classifier_source"] == "sklearn"
    assert t_sk["status"] == "open"
    assert t_sk["organization_id"] == org_id
    assert t_sk["created_by_user_id"] == cust_id

    # 2. POST /api/v1/tickets with classifier="llm" (real HFLocalProvider)
    llm_create = await client.post(
        "/api/v1/tickets",
        headers=auth_headers(cust_token),
        json={
            "subject": "Cannot reset MFA password token",
            "description": "Our admin user is locked out and password reset emails never arrive.",
            "classifier": "llm",
        },
    )
    assert llm_create.status_code == 201, llm_create.text
    t_llm = llm_create.json()
    _assert_valid_taxonomy(t_llm)
    assert t_llm["classifier_source"] == "llm"
    assert t_llm["status"] == "open"
    assert t_llm["organization_id"] == org_id

    # 3. POST /api/v1/tickets/classify for both methods
    for method in ("sklearn", "llm"):
        clf_resp = await client.post(
            "/api/v1/tickets/classify",
            headers=auth_headers(cust_token),
            json={
                "subject": "Application throws 500 error on export",
                "description": "Every CSV export fails with HTTP 500 Internal Server Error.",
                "method": method,
            },
        )
        assert clf_resp.status_code == 200, clf_resp.text
        _assert_valid_taxonomy(clf_resp.json())

    # 4. Verify PostgreSQL persistence in tickets and llm_usage_logs
    ticket_count = await db_conn.fetchval(
        "SELECT COUNT(*) FROM tickets WHERE organization_id = $1",
        uuid.UUID(org_id),
    )
    assert ticket_count == 2

    usage_rows = await db_conn.fetch(
        """
        SELECT feature, prompt_tokens, completion_tokens, total_tokens, latency_ms
        FROM llm_usage_logs
        WHERE organization_id = $1 AND feature = 'classification'
        """,
        uuid.UUID(org_id),
    )
    assert len(usage_rows) >= 2
    for row in usage_rows:
        assert row["prompt_tokens"] > 0
        assert row["completion_tokens"] > 0
        assert row["total_tokens"] == row["prompt_tokens"] + row["completion_tokens"]
        assert row["latency_ms"] > 0


@pytest.mark.asyncio(loop_scope="session")
async def test_tickets_rbac_and_tenant_isolation(
    client: httpx.AsyncClient,
    register_org,
    register_user,
    create_user_as_admin,
    login_user,
) -> None:
    """Enforces customer own-ticket isolation, agent/admin org access, and 404 cross-tenant."""
    org_a = await register_org("Tickets A", "tickets-a", "admin@tickets-a.example.com")
    org_b = await register_org("Tickets B", "tickets-b", "admin@tickets-b.example.com")
    admin_a = org_a["access_token"]
    admin_b = org_b["access_token"]

    await create_user_as_admin(
        admin_a, "agent@tickets-a.example.com", "AgentPass123!", "Agent A", "agent"
    )
    agent_a = (
        await login_user("agent@tickets-a.example.com", "AgentPass123!", "tickets-a")
    ).json()["access_token"]

    cust1_token = (
        await register_user("tickets-a", "cust1@tickets-a.example.com", "CustPass123!")
    ).json()["access_token"]
    cust2_token = (
        await register_user("tickets-a", "cust2@tickets-a.example.com", "CustPass123!")
    ).json()["access_token"]

    t1 = (
        await client.post(
            "/api/v1/tickets",
            headers=auth_headers(cust1_token),
            json={
                "subject": "Cust 1 Billing Issue",
                "description": "Need help with duplicate invoice on my billing page.",
                "classifier": "sklearn",
            },
        )
    ).json()
    t2 = (
        await client.post(
            "/api/v1/tickets",
            headers=auth_headers(cust2_token),
            json={
                "subject": "Cust 2 Login Error",
                "description": "SSO login returns invalid SAML assertion error.",
                "classifier": "sklearn",
            },
        )
    ).json()

    # Customer 1 sees only own ticket; 403 on Customer 2's ticket
    list_c1 = await client.get("/api/v1/tickets", headers=auth_headers(cust1_token))
    assert list_c1.status_code == 200
    assert [t["id"] for t in list_c1.json()] == [t1["id"]]

    assert (
        await client.get(f"/api/v1/tickets/{t1['id']}", headers=auth_headers(cust1_token))
    ).status_code == 200
    assert (
        await client.get(f"/api/v1/tickets/{t2['id']}", headers=auth_headers(cust1_token))
    ).status_code == 403

    # Customer cannot PATCH even own ticket (403)
    assert (
        await client.patch(
            f"/api/v1/tickets/{t1['id']}",
            headers=auth_headers(cust1_token),
            json={"status": "closed"},
        )
    ).status_code == 403

    # Agent and Admin see all Org A tickets and can PATCH status & assigned_department
    for staff_token in (agent_a, admin_a):
        list_staff = await client.get("/api/v1/tickets", headers=auth_headers(staff_token))
        assert list_staff.status_code == 200
        assert {t["id"] for t in list_staff.json()} == {t1["id"], t2["id"]}
        assert (
            await client.get(f"/api/v1/tickets/{t1['id']}", headers=auth_headers(staff_token))
        ).status_code == 200

    patch_resp = await client.patch(
        f"/api/v1/tickets/{t1['id']}",
        headers=auth_headers(agent_a),
        json={"status": "in_progress", "assigned_department": "billing_support"},
    )
    assert patch_resp.status_code == 200, patch_resp.text
    assert patch_resp.json()["status"] == "in_progress"
    assert patch_resp.json()["assigned_department"] == "billing_support"

    # Org B sees empty list and gets 404 on Org A ticket GET & PATCH
    list_b = await client.get("/api/v1/tickets", headers=auth_headers(admin_b))
    assert list_b.status_code == 200
    assert list_b.json() == []

    assert (
        await client.get(f"/api/v1/tickets/{t1['id']}", headers=auth_headers(admin_b))
    ).status_code == 404
    assert (
        await client.patch(
            f"/api/v1/tickets/{t1['id']}",
            headers=auth_headers(admin_b),
            json={"status": "closed"},
        )
    ).status_code == 404
