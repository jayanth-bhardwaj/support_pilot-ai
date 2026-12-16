"""M1 black-box tests for registration, Argon2 hashing, PyJWT claims, login, and RBAC."""

from __future__ import annotations

import os
import time
import uuid

import asyncpg
import httpx
import jwt
import pytest
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher

from tests.conftest import auth_headers


@pytest.mark.asyncio(loop_scope="session")
async def test_register_org_success_and_duplicate_slug_conflict(
    client: httpx.AsyncClient,
    register_org,
) -> None:
    """POST /api/v1/auth/register-org creates org + admin (201) and rejects duplicate slug (409)."""
    data = await register_org(
        name="Acme Corp",
        slug="acme-corp",
        admin_email="admin@acme.example.com",
        admin_password="AdminPassword123!",
        admin_full_name="Alice Admin",
    )

    assert data["token_type"] == "bearer"
    assert isinstance(data["access_token"], str) and len(data["access_token"]) > 20

    org = data["organization"]
    assert org["name"] == "Acme Corp"
    assert org["slug"] == "acme-corp"
    uuid.UUID(org["id"])

    user = data["user"]
    assert user["email"] == "admin@acme.example.com"
    assert user["full_name"] == "Alice Admin"
    assert user["role"] == "admin"
    assert user["is_active"] is True
    assert user["organization_id"] == org["id"]
    uuid.UUID(user["id"])

    # Duplicate slug -> 409 Conflict
    dup_resp = await client.post(
        "/api/v1/auth/register-org",
        json={
            "organization_name": "Acme Duplicate",
            "organization_slug": "acme-corp",
            "admin_email": "other@acme.example.com",
            "admin_password": "AdminPassword123!",
            "admin_full_name": "Bob Admin",
        },
    )
    assert dup_resp.status_code == 409


@pytest.mark.asyncio(loop_scope="session")
async def test_customer_self_registration_and_guards(
    register_org,
    register_user,
) -> None:
    """POST /api/v1/auth/register allows customer signup (201) and enforces 403/404/409."""
    org_data = await register_org("Beta Inc", "beta-inc", "admin@beta.example.com")
    org_id = org_data["organization"]["id"]

    # Default role omitted -> customer (201)
    resp = await register_user(
        organization_slug="beta-inc",
        email="cust1@beta.example.com",
        password="CustPassword123!",
        full_name="Charlie Customer",
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["token_type"] == "bearer"
    assert body["user"]["role"] == "customer"
    assert body["user"]["organization_id"] == org_id
    assert body["organization"]["slug"] == "beta-inc"

    # Explicit role="customer" -> 201
    resp_explicit = await register_user(
        organization_slug="beta-inc",
        email="cust2@beta.example.com",
        role="customer",
    )
    assert resp_explicit.status_code == 201
    assert resp_explicit.json()["user"]["role"] == "customer"

    # Attempting role != "customer" -> 403 Forbidden
    for forbidden_role in ("admin", "agent"):
        bad_role_resp = await register_user(
            organization_slug="beta-inc",
            email=f"{forbidden_role}@beta.example.com",
            role=forbidden_role,
        )
        assert bad_role_resp.status_code == 403

    # Unknown organization_slug -> 404 Not Found
    unknown_org_resp = await register_user(
        organization_slug="nonexistent-org",
        email="nobody@nowhere.example.com",
    )
    assert unknown_org_resp.status_code == 404

    # Duplicate email in same org -> 409 Conflict
    dup_resp = await register_user(
        organization_slug="beta-inc",
        email="cust1@beta.example.com",
    )
    assert dup_resp.status_code == 409


@pytest.mark.asyncio(loop_scope="session")
async def test_admin_create_users_rbac_and_duplicate(
    client: httpx.AsyncClient,
    register_org,
    register_user,
    create_user_as_admin,
) -> None:
    """POST /api/v1/auth/users lets admin create any role (201) and denies agent/customer (403)."""
    org_data = await register_org("Gamma LLC", "gamma-llc", "admin@gamma.example.com")
    admin_token = org_data["access_token"]
    org_id = org_data["organization"]["id"]

    # Admin creates agent, customer, and another admin -> 201
    tokens_by_role: dict[str, str] = {"admin": admin_token}
    for role in ("admin", "agent", "customer"):
        email = f"created-{role}@gamma.example.com"
        resp = await create_user_as_admin(
            admin_token=admin_token,
            email=email,
            password="UserPass123!",
            full_name=f"Created {role}",
            role=role,
        )
        assert resp.status_code == 201, resp.text
        created = resp.json()
        assert created["email"] == email
        assert created["role"] == role
        assert created["organization_id"] == org_id
        assert created["is_active"] is True

        login_resp = await client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": "UserPass123!", "organization_slug": "gamma-llc"},
        )
        assert login_resp.status_code == 200
        tokens_by_role[role] = login_resp.json()["access_token"]

    # Duplicate email in same org -> 409 Conflict
    dup_resp = await create_user_as_admin(
        admin_token=admin_token,
        email="created-agent@gamma.example.com",
        role="agent",
    )
    assert dup_resp.status_code == 409

    # Self-registered customer also exists
    cust_reg = await register_user("gamma-llc", "selfcust@gamma.example.com")
    assert cust_reg.status_code == 201
    self_cust_token = cust_reg.json()["access_token"]

    # Agent and customer are forbidden from creating users -> 403
    for non_admin_token in (tokens_by_role["agent"], tokens_by_role["customer"], self_cust_token):
        forbidden = await create_user_as_admin(
            admin_token=non_admin_token,
            email="unauthorized@gamma.example.com",
            role="customer",
        )
        assert forbidden.status_code == 403

    # Unauthenticated -> 401
    unauth = await client.post(
        "/api/v1/auth/users",
        json={
            "email": "noauth@gamma.example.com",
            "password": "UserPass123!",
            "full_name": "No Auth",
            "role": "customer",
        },
    )
    assert unauth.status_code == 401


@pytest.mark.asyncio(loop_scope="session")
async def test_password_stored_as_argon2_hash(
    db_conn: asyncpg.Connection,
    register_org,
    register_user,
) -> None:
    """users.hashed_password must store an Argon2 hash ($argon2...) and never plaintext."""
    raw_admin_pw = "SuperSecretAdmin!99"
    raw_cust_pw = "SuperSecretCust!88"

    await register_org(
        name="Hash Org",
        slug="hash-org",
        admin_email="admin@hash.example.com",
        admin_password=raw_admin_pw,
    )
    cust_resp = await register_user(
        organization_slug="hash-org",
        email="cust@hash.example.com",
        password=raw_cust_pw,
    )
    assert cust_resp.status_code == 201

    hasher = PasswordHash((Argon2Hasher(),))
    for email, plaintext in (("admin@hash.example.com", raw_admin_pw), ("cust@hash.example.com", raw_cust_pw)):
        row = await db_conn.fetchrow(
            "SELECT hashed_password FROM users WHERE email = $1",
            email,
        )
        assert row is not None
        stored = row["hashed_password"]
        assert stored != plaintext
        assert stored.startswith("$argon2"), f"Expected Argon2 hash, got {stored[:16]!r}"
        assert hasher.verify(plaintext, stored)


@pytest.mark.asyncio(loop_scope="session")
async def test_login_jwt_claims_and_error_cases(
    db_conn: asyncpg.Connection,
    register_org,
    register_user,
    login_user,
) -> None:
    """POST /api/v1/auth/login returns valid PyJWT claims and enforces 401/400/403."""
    org_a = await register_org("Login Org A", "login-a", "admin@login-a.example.com", "PassA123!")
    await register_org("Login Org B", "login-b", "admin@login-b.example.com", "PassB123!")

    # Register unique user in Org A and shared email in both Org A and Org B
    uniq_resp = await register_user("login-a", "unique@login.example.com", "UniquePass123!")
    assert uniq_resp.status_code == 201
    uniq_user = uniq_resp.json()["user"]

    shared_a = await register_user("login-a", "shared@login.example.com", "SharedPass123!")
    shared_b = await register_user("login-b", "shared@login.example.com", "SharedPass123!")
    assert shared_a.status_code == 201 and shared_b.status_code == 201

    # Login with single-org user (organization_slug omitted) -> 200 + PyJWT claims
    ok_resp = await login_user("unique@login.example.com", "UniquePass123!")
    assert ok_resp.status_code == 200
    body = ok_resp.json()
    assert body["token_type"] == "bearer"

    secret = os.environ["JWT_SECRET_KEY"]
    alg = os.environ.get("JWT_ALGORITHM", "HS256")
    claims = jwt.decode(body["access_token"], secret, algorithms=[alg])
    assert claims["sub"] == uniq_user["id"]
    assert claims["org_id"] == org_a["organization"]["id"]
    assert claims["role"] == "customer"
    assert claims["email"] == "unique@login.example.com"
    assert isinstance(claims["exp"], int)
    if "iat" in claims:
        assert claims["exp"] > claims["iat"]

    # Wrong password -> 401
    wrong_pw = await login_user("unique@login.example.com", "WrongPassword!", "login-a")
    assert wrong_pw.status_code == 401

    # Unknown organization_slug -> 401
    bad_slug = await login_user("unique@login.example.com", "UniquePass123!", "no-such-org")
    assert bad_slug.status_code == 401

    # Omitted organization_slug when email exists in 2+ orgs -> 400
    ambiguous = await login_user("shared@login.example.com", "SharedPass123!")
    assert ambiguous.status_code == 400

    # Deactivated user (is_active=false) -> 403
    await db_conn.execute("UPDATE users SET is_active = false WHERE id = $1", uuid.UUID(uniq_user["id"]))
    inactive_resp = await login_user("unique@login.example.com", "UniquePass123!", "login-a")
    assert inactive_resp.status_code == 403


@pytest.mark.asyncio(loop_scope="session")
async def test_auth_me_valid_invalid_expired_and_inactive(
    client: httpx.AsyncClient,
    db_conn: asyncpg.Connection,
    register_org,
) -> None:
    """GET /api/v1/auth/me enforces valid JWT (200), missing/invalid/expired (401), inactive (403)."""
    org_data = await register_org("Me Org", "me-org", "admin@me.example.com")
    token = org_data["access_token"]
    user = org_data["user"]

    # Valid token -> 200
    me_ok = await client.get("/api/v1/auth/me", headers=auth_headers(token))
    assert me_ok.status_code == 200
    assert me_ok.json()["id"] == user["id"]
    assert me_ok.json()["email"] == "admin@me.example.com"
    assert me_ok.json()["organization_id"] == org_data["organization"]["id"]

    # Missing token -> 401
    me_missing = await client.get("/api/v1/auth/me")
    assert me_missing.status_code == 401

    # Invalid signature -> 401
    bad_sig_token = jwt.encode(
        {
            "sub": user["id"],
            "org_id": org_data["organization"]["id"],
            "role": "admin",
            "email": user["email"],
            "iat": int(time.time()),
            "exp": int(time.time()) + 3600,
        },
        "completely-wrong-secret-key-not-valid-1234",
        algorithm="HS256",
    )
    me_bad_sig = await client.get("/api/v1/auth/me", headers=auth_headers(bad_sig_token))
    assert me_bad_sig.status_code == 401

    # Expired token -> 401
    secret = os.environ["JWT_SECRET_KEY"]
    alg = os.environ.get("JWT_ALGORITHM", "HS256")
    expired_token = jwt.encode(
        {
            "sub": user["id"],
            "org_id": org_data["organization"]["id"],
            "role": "admin",
            "email": user["email"],
            "iat": int(time.time()) - 7200,
            "exp": int(time.time()) - 60,
        },
        secret,
        algorithm=alg,
    )
    me_expired = await client.get("/api/v1/auth/me", headers=auth_headers(expired_token))
    assert me_expired.status_code == 401

    # Deactivated user with valid token -> 403
    await db_conn.execute("UPDATE users SET is_active = false WHERE id = $1", uuid.UUID(user["id"]))
    me_inactive = await client.get("/api/v1/auth/me", headers=auth_headers(token))
    assert me_inactive.status_code == 403
