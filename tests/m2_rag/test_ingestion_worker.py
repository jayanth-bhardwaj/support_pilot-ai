"""M2 black-box tests for document upload, RBAC, validation, Redis queue, and worker ingestion."""

from __future__ import annotations

import io
import json
import os
import uuid
from pathlib import Path

import asyncpg
import docx
import httpx
import openpyxl
import pytest
import redis.asyncio as aioredis
from reportlab.pdfgen import canvas

from tests.conftest import auth_headers


def _make_pdf_bytes(lines: list[str]) -> bytes:
    buf = io.BytesIO()
    pdf = canvas.Canvas(buf)
    y = 740
    for line in lines:
        pdf.drawString(72, y, line)
        y -= 20
    pdf.save()
    return buf.getvalue()


def _make_docx_bytes(heading: str, paragraphs: list[str]) -> bytes:
    document = docx.Document()
    document.add_heading(heading, level=1)
    for para in paragraphs:
        document.add_paragraph(para)
    buf = io.BytesIO()
    document.save(buf)
    return buf.getvalue()


def _make_xlsx_bytes(rows: list[list[str]]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "KnowledgeBase"
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _resolve_storage_path(repo_root: Path, storage_path: str) -> Path:
    p = Path(storage_path)
    return p.resolve() if p.is_absolute() else (repo_root / p).resolve()


@pytest.mark.asyncio(loop_scope="session")
async def test_admin_upload_formats_queue_payload_and_worker_ingestion(
    client: httpx.AsyncClient,
    db_conn: asyncpg.Connection,
    redis_client: aioredis.Redis,
    repo_root: Path,
    register_org,
    drain_ingestion_queue,
) -> None:
    """Admin uploads PDF, DOCX, XLSX, MD -> queued in Redis -> worker ingests chunks & vectors."""
    org_data = await register_org("Docs Org", "docs-org", "admin@docs.example.com")
    admin_token = org_data["access_token"]
    org_id = org_data["organization"]["id"]

    uploads = [
        (
            "refund_guide.pdf",
            "application/pdf",
            _make_pdf_bytes(
                [
                    "SupportPilot PDF Refund Guide.",
                    "Customers may request a full subscription refund within 30 days.",
                    "Annual enterprise contracts are prorated after manager approval.",
                ]
            ),
            "pdf",
        ),
        (
            "onboarding_manual.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            _make_docx_bytes(
                "Workspace Onboarding Manual",
                [
                    "New administrators configure team roles under Settings -> Access Control.",
                    "Supported roles include admin, agent, and customer with strict tenant isolation.",
                ],
            ),
            "docx",
        ),
        (
            "sla_matrix.xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            _make_xlsx_bytes(
                [
                    ["Tier", "First Response SLA", "Support Channel"],
                    ["Enterprise", "15 minutes", "24/7 Priority Phone and Portal"],
                    ["Pro", "4 business hours", "Email and Web Chat"],
                ]
            ),
            "xlsx",
        ),
        (
            "troubleshooting.md",
            "text/markdown",
            (
                "# Troubleshooting FAQ\n\n"
                "If webhooks return HTTP 401, rotate your HMAC signing secret in Settings.\n"
                "Retry backoff runs with exponential intervals up to 6 hours.\n"
            ).encode("utf-8"),
            "markdown",
        ),
    ]

    created_docs: list[dict] = []
    for fname, mime, payload_bytes, expected_type in uploads:
        resp = await client.post(
            "/api/v1/documents/upload",
            headers=auth_headers(admin_token),
            files={"file": (fname, payload_bytes, mime)},
        )
        assert resp.status_code == 202, f"Upload failed for {fname}: {resp.status_code} {resp.text}"
        doc = resp.json()
        assert doc["filename"] == fname
        assert doc["file_type"] == expected_type
        assert doc["status"] == "pending"
        assert doc["organization_id"] == org_id
        assert doc["chunk_count"] == 0
        assert _resolve_storage_path(repo_root, doc["storage_path"]).is_file()
        created_docs.append(doc)

    # Verify Redis queue contains the exact job payload contract before worker drains
    queue_key = os.environ.get("INGESTION_QUEUE_KEY", "supportpilot:ingestion_queue")
    raw_jobs = await redis_client.lrange(queue_key, 0, -1)
    assert len(raw_jobs) == len(uploads)

    queued_by_doc_id = {}
    for raw in raw_jobs:
        job = json.loads(raw)
        assert {
            "job_id",
            "document_id",
            "organization_id",
            "storage_path",
            "filename",
            "file_type",
            "attempt",
        }.issubset(job.keys())
        assert job["organization_id"] == org_id
        assert job["attempt"] == 1
        queued_by_doc_id[job["document_id"]] = job

    assert set(queued_by_doc_id.keys()) == {d["id"] for d in created_docs}

    # Run real worker process until all 4 documents complete
    doc_ids = [d["id"] for d in created_docs]
    await drain_ingestion_queue(doc_ids)

    # Verify API reports completed status and chunk_count >= 1
    list_resp = await client.get("/api/v1/documents", headers=auth_headers(admin_token))
    assert list_resp.status_code == 200
    listed = {d["id"]: d for d in list_resp.json()}
    assert set(listed.keys()) == set(doc_ids)

    for doc_id in doc_ids:
        detail_resp = await client.get(
            f"/api/v1/documents/{doc_id}",
            headers=auth_headers(admin_token),
        )
        assert detail_resp.status_code == 200
        detail = detail_resp.json()
        assert detail["status"] == "completed", f"Doc {detail['filename']} failed: {detail}"
        assert detail["error_message"] is None
        assert detail["chunk_count"] >= 1

        # Verify PG document_chunks rows have VECTOR(384) embeddings and non-null TSVECTOR
        chunk_rows = await db_conn.fetch(
            """
            SELECT id, organization_id, chunk_index, content,
                   vector_dims(embedding) AS dims,
                   search_vector::text AS sv
            FROM document_chunks
            WHERE document_id = $1
            ORDER BY chunk_index
            """,
            uuid.UUID(doc_id),
        )
        assert len(chunk_rows) == detail["chunk_count"]
        for row in chunk_rows:
            assert str(row["organization_id"]) == org_id
            assert len(row["content"].strip()) > 0
            assert row["dims"] == 384
            assert row["sv"] is not None and len(row["sv"]) > 0


@pytest.mark.asyncio(loop_scope="session")
async def test_documents_rbac_and_input_validation_and_filename_sanitization(
    client: httpx.AsyncClient,
    repo_root: Path,
    register_org,
    create_user_as_admin,
    login_user,
) -> None:
    """RBAC denies agent/customer mutations; rejects empty/unsupported files; sanitizes traversal."""
    org_data = await register_org("RBAC Docs", "rbac-docs", "admin@rbac-docs.example.com")
    admin_token = org_data["access_token"]
    org_id = org_data["organization"]["id"]

    await create_user_as_admin(
        admin_token, "agent@rbac-docs.example.com", "AgentPass123!", "Agent User", "agent"
    )
    await create_user_as_admin(
        admin_token, "cust@rbac-docs.example.com", "CustPass123!", "Customer User", "customer"
    )
    agent_token = (
        await login_user("agent@rbac-docs.example.com", "AgentPass123!", "rbac-docs")
    ).json()["access_token"]
    cust_token = (
        await login_user("cust@rbac-docs.example.com", "CustPass123!", "rbac-docs")
    ).json()["access_token"]

    # Path traversal filename sanitized safely
    traversal_resp = await client.post(
        "/api/v1/documents/upload",
        headers=auth_headers(admin_token),
        files={"file": ("../../evil.md", b"# Safe Content\nSanitized upload.", "text/markdown")},
    )
    assert traversal_resp.status_code == 202, traversal_resp.text
    doc = traversal_resp.json()
    assert doc["filename"] == "evil.md"
    assert ".." not in doc["filename"]
    assert ".." not in Path(doc["storage_path"]).parts
    resolved = _resolve_storage_path(repo_root, doc["storage_path"])
    assert resolved.is_file()
    assert org_id in str(resolved)
    assert resolved.is_relative_to(repo_root.resolve())

    # Agent can list/get documents, cannot upload or delete
    assert (await client.get("/api/v1/documents", headers=auth_headers(agent_token))).status_code == 200
    assert (
        await client.get(f"/api/v1/documents/{doc['id']}", headers=auth_headers(agent_token))
    ).status_code == 200
    assert (
        await client.post(
            "/api/v1/documents/upload",
            headers=auth_headers(agent_token),
            files={"file": ("note.md", b"hello", "text/markdown")},
        )
    ).status_code == 403
    assert (
        await client.delete(f"/api/v1/documents/{doc['id']}", headers=auth_headers(agent_token))
    ).status_code == 403

    # Customer cannot list, get, upload, or delete documents
    assert (await client.get("/api/v1/documents", headers=auth_headers(cust_token))).status_code == 403
    assert (
        await client.get(f"/api/v1/documents/{doc['id']}", headers=auth_headers(cust_token))
    ).status_code == 403
    assert (
        await client.post(
            "/api/v1/documents/upload",
            headers=auth_headers(cust_token),
            files={"file": ("note.md", b"hello", "text/markdown")},
        )
    ).status_code == 403
    assert (
        await client.delete(f"/api/v1/documents/{doc['id']}", headers=auth_headers(cust_token))
    ).status_code == 403

    # 0-byte file rejected (400 or 422)
    empty_resp = await client.post(
        "/api/v1/documents/upload",
        headers=auth_headers(admin_token),
        files={"file": ("empty.md", b"", "text/markdown")},
    )
    assert empty_resp.status_code in (400, 422)

    # Unsupported .exe extension rejected (400 or 422)
    exe_resp = await client.post(
        "/api/v1/documents/upload",
        headers=auth_headers(admin_token),
        files={"file": ("malware.exe", b"MZ\x90\x00binary", "application/octet-stream")},
    )
    assert exe_resp.status_code in (400, 422)


@pytest.mark.asyncio(loop_scope="session")
async def test_delete_document_removes_db_and_file_and_worker_skips_deleted_job(
    client: httpx.AsyncClient,
    db_conn: asyncpg.Connection,
    repo_root: Path,
    register_org,
    drain_ingestion_queue,
) -> None:
    """DELETE removes DB rows and file on disk; worker gracefully skips pre-deleted jobs."""
    org_data = await register_org("Delete Org", "delete-org", "admin@delete.example.com")
    admin_token = org_data["access_token"]

    # Upload two docs before starting worker
    resp_del = await client.post(
        "/api/v1/documents/upload",
        headers=auth_headers(admin_token),
        files={"file": ("to_delete.md", b"# Temporary Doc\nDelete before worker runs.", "text/markdown")},
    )
    resp_keep = await client.post(
        "/api/v1/documents/upload",
        headers=auth_headers(admin_token),
        files={"file": ("to_keep.md", b"# Persistent Doc\nKeep and process this document.", "text/markdown")},
    )
    assert resp_del.status_code == 202 and resp_keep.status_code == 202
    doc_del = resp_del.json()
    doc_keep = resp_keep.json()

    del_disk_path = _resolve_storage_path(repo_root, doc_del["storage_path"])
    keep_disk_path = _resolve_storage_path(repo_root, doc_keep["storage_path"])
    assert del_disk_path.is_file()
    assert keep_disk_path.is_file()

    # Delete first doc BEFORE worker dequeues its queued Redis job
    del_resp = await client.delete(
        f"/api/v1/documents/{doc_del['id']}",
        headers=auth_headers(admin_token),
    )
    assert del_resp.status_code == 204
    assert not del_disk_path.exists()
    assert (
        await client.get(f"/api/v1/documents/{doc_del['id']}", headers=auth_headers(admin_token))
    ).status_code == 404

    # Worker skips orphaned job cleanly without crashing and completes doc_keep
    await drain_ingestion_queue([doc_keep["id"]])
    keep_detail = await client.get(
        f"/api/v1/documents/{doc_keep['id']}",
        headers=auth_headers(admin_token),
    )
    assert keep_detail.status_code == 200
    assert keep_detail.json()["status"] == "completed"
    assert keep_detail.json()["chunk_count"] >= 1

    # Now delete completed doc_keep -> cascades chunks and removes file on disk
    del_keep_resp = await client.delete(
        f"/api/v1/documents/{doc_keep['id']}",
        headers=auth_headers(admin_token),
    )
    assert del_keep_resp.status_code == 204
    assert not keep_disk_path.exists()

    remaining_docs = await db_conn.fetchval(
        "SELECT COUNT(*) FROM documents WHERE id = $1", uuid.UUID(doc_keep["id"])
    )
    remaining_chunks = await db_conn.fetchval(
        "SELECT COUNT(*) FROM document_chunks WHERE document_id = $1", uuid.UUID(doc_keep["id"])
    )
    assert remaining_docs == 0
    assert remaining_chunks == 0
