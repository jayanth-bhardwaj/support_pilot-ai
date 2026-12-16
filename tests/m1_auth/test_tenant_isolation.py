"""M1 black-box tests for strict multi-tenant isolation."""

from __future__ import annotations

import base64
import json
import os
import uuid

import asyncpg
import httpx
import jwt
import pytest

from tests.conftest import auth_headers


@pytest.mark.asyncio(loop_scope="session")
async def test_same_email_registers_and_logs_in_independently_across_orgs(
    register_org,
    register_user,
    login_user,
) -> None:
    """Same email can register independently in Org A and Org B with isolated identities."""
    org_a = await register_org("Tenant Alpha", "tenant-alpha", "owner@alpha.example.com")
    org_b = await register_org("Tenant Beta", "tenant-beta", "owner@beta.example.com")

    shared_email = "alex@shared.example.com"
    reg_a = await register_user("tenant-alpha", shared_email, "AlphaPass123!", "Alex Alpha")
    reg_b = await register_user("tenant-beta", shared_email, "BetaPass123!", "Alex Beta")
    assert reg_a.status_code == 201
    assert reg_b.status_code == 201

    user_a = reg_a.json()["user"]
    user_b = reg_b.json()["user"]
    assert user_a["id"] != user_b["id"]
    assert user_a["organization_id"] == org_a["organization"]["id"]
    assert user_b["organization_id"] == org_b["organization"]["id"]

    # Scoped logins route to distinct org users
    login_a = await login_user(shared_email, "AlphaPass123!", "tenant-alpha")
    login_b = await login_user(shared_email, "BetaPass123!", "tenant-beta")
    assert login_a.status_code == 200
    assert login_b.status_code == 200
    assert login_a.json()["user"]["id"] == user_a["id"]
    assert login_b.json()["user"]["id"] == user_b["id"]

    # Wrong org password does not cross over
    cross_login = await login_user(shared_email, "BetaPass123!", "tenant-alpha")
    assert cross_login.status_code == 401

    # Unscoped login with ambiguous email across 2 orgs -> 400
    ambiguous = await login_user(shared_email, "AlphaPass123!")
    assert ambiguous.status_code == 400


@pytest.mark.asyncio(loop_scope="session")
async def test_admin_user_creation_strictly_scoped_to_own_org(
    client: httpx.AsyncClient,
    db_conn: asyncpg.Connection,
    register_org,
) -> None:
    """Admin in Org A can never create users inside Org B even with forged org fields."""
    org_a = await register_org("Org One", "org-one", "admin@one.example.com")
    org_b = await register_org("Org Two", "org-two", "admin@two.example.com")

    org_a_id = org_a["organization"]["id"]
    org_b_id = org_b["organization"]["id"]
    admin_a_token = org_a["access_token"]

    # Attempt 1: pass mismatched organization_id in payload
    resp_with_org_id = await client.post(
        "/api/v1/auth/users",
        headers=auth_headers(admin_a_token),
        json={
            "email": "injected1@org-one.example.com",
            "password": "UserPass123!",
            "full_name": "Injected One",
            "role": "agent",
            "organization_id": org_b_id,
        },
    )
    assert resp_with_org_id.status_code in (201, 403, 422)
    if resp_with_org_id.status_code == 201:
        assert resp_with_org_id.json()["organization_id"] == org_a_id

    # Attempt 2: pass Org B organization_slug in payload
    resp_with_slug = await client.post(
        "/api/v1/auth/users",
        headers=auth_headers(admin_a_token),
        json={
            "email": "injected2@org-one.example.com",
            "password": "UserPass123!",
            "full_name": "Injected Two",
            "role": "agent",
            "organization_slug": "org-two",
        },
    )
    assert resp_with_slug.status_code in (201, 403, 422)
    if resp_with_slug.status_code == 201:
        assert resp_with_slug.json()["organization_id"] == org_a_id

    # Verify in PostgreSQL that zero users with those emails exist in Org B
    org_b_leaks = await db_conn.fetchval(
        """
        SELECT COUNT(*) FROM users
        WHERE organization_id = $1 AND email IN ('injected1@org-one.example.com', 'injected2@org-one.example.com')
        """,
        uuid.UUID(org_b_id),
    )
    assert org_b_leaks == 0


@pytest.mark.asyncio(loop_scope="session")
async def test_cross_org_jwt_claims_and_tamper_rejection(
    client: httpx.AsyncClient,
    register_org,
) -> None:
    """JWT org_id claims strictly match issuing org and tampered org_id payloads are rejected."""
    org_a = await register_org("Claim Org A", "claim-a", "admin@claim-a.example.com")
    org_b = await register_org("Claim Org B", "claim-b", "admin@claim-b.example.com")

    secret = os.environ["JWT_SECRET_KEY"]
    alg = os.environ.get("JWT_ALGORITHM", "HS256")

    claims_a = jwt.decode(org_a["access_token"], secret, algorithms=[alg])
    claims_b = jwt.decode(org_b["access_token"], secret, algorithms=[alg])
    assert claims_a["org_id"] == org_a["organization"]["id"]
    assert claims_b["org_id"] == org_b["organization"]["id"]
    assert claims_a["org_id"] != claims_b["org_id"]

    # /me strictly reflects the token's org
    me_a = await client.get("/api/v1/auth/me", headers=auth_headers(org_a["access_token"]))
    me_b = await client.get("/api/v1/auth/me", headers=auth_headers(org_b["access_token"]))
    assert me_a.status_code == 200 and me_b.status_code == 200
    assert me_a.json()["organization_id"] == org_a["organization"]["id"]
    assert me_b.json()["organization_id"] == org_b["organization"]["id"]

    # Tamper payload org_id without re-signing -> 401
    header_b64, payload_b64, sig_b64 = org_a["access_token"].split(".")
    padded = payload_b64 + "=" * (-len(payload_b64) % 4)
    tampered_payload = json.loads(base64.urlsafe_b64decode(padded))
    tampered_payload["org_id"] = org_b["organization"]["id"]
    tampered_b64 = (
        base64.urlsafe_b64encode(json.dumps(tampered_payload, separators=(",", ":")).encode())
        .decode()
        .rstrip("=")
    )
    tampered_token = f"{header_b64}.{tampered_b64}.{sig_b64}"

    tampered_resp = await client.get("/api/v1/auth/me", headers=auth_headers(tampered_token))
    assert tampered_resp.status_code == 401
