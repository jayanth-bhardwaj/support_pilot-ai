from pathlib import Path
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import settings
from backend.app.core.deps import require_roles
from backend.app.db.models_auth import User
from backend.app.db.models_rag import Document
from backend.app.db.session import get_db
from backend.app.schemas.documents import DocumentOut, RagQueryRequest, RagQueryResponse
from backend.app.services.ingestion import compute_sha256, resolve_file_type, sanitize_filename
from backend.app.services.queue import build_ingestion_job_payload, enqueue_ingestion_job
from backend.app.services.rag import answer_query

router = APIRouter(prefix="/api/v1", tags=["documents", "rag"])


@router.post(
    "/documents/upload",
    response_model=DocumentOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def upload_document(
    file: UploadFile = File(...),
    current_user: User = Depends(require_roles("admin")),
    db: AsyncSession = Depends(get_db),
) -> DocumentOut:
    try:
        sanitized_name = sanitize_filename(file.filename)
        file_type = resolve_file_type(sanitized_name)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty (0 bytes)",
        )

    doc_id = uuid4()
    org_dir = Path(settings.UPLOAD_DIR) / str(current_user.organization_id)
    org_dir.mkdir(parents=True, exist_ok=True)
    target_path = org_dir / f"{doc_id}_{sanitized_name}"
    target_path.write_bytes(raw_bytes)
    storage_path = target_path.as_posix()

    doc = Document(
        id=doc_id,
        organization_id=current_user.organization_id,
        uploaded_by=current_user.id,
        filename=sanitized_name,
        file_type=file_type,
        content_hash=compute_sha256(raw_bytes),
        storage_path=storage_path,
        status="pending",
        chunk_count=0,
    )
    db.add(doc)
    await db.commit()
    await db.refresh(doc)

    job_payload = build_ingestion_job_payload(
        document_id=doc.id,
        organization_id=doc.organization_id,
        storage_path=storage_path,
        filename=doc.filename,
        file_type=doc.file_type,
        attempt=1,
    )
    try:
        await enqueue_ingestion_job(job_payload)
    except Exception as exc:
        doc.status = "failed"
        doc.error_message = f"Failed to enqueue ingestion job: {exc}"
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Failed to enqueue document for ingestion",
        ) from exc

    return DocumentOut.model_validate(doc)


@router.get("/documents", response_model=list[DocumentOut], status_code=status.HTTP_200_OK)
async def list_documents(
    current_user: User = Depends(require_roles("admin", "agent")),
    db: AsyncSession = Depends(get_db),
) -> list[DocumentOut]:
    result = await db.execute(
        select(Document)
        .where(Document.organization_id == current_user.organization_id)
        .order_by(Document.created_at.desc())
    )
    docs = result.scalars().all()
    return [DocumentOut.model_validate(doc) for doc in docs]


@router.get("/documents/{document_id}", response_model=DocumentOut, status_code=status.HTTP_200_OK)
async def get_document(
    document_id: UUID,
    current_user: User = Depends(require_roles("admin", "agent")),
    db: AsyncSession = Depends(get_db),
) -> DocumentOut:
    result = await db.execute(
        select(Document).where(
            Document.id == document_id,
            Document.organization_id == current_user.organization_id,
        )
    )
    doc = result.scalar_one_or_none()
    if doc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found",
        )
    return DocumentOut.model_validate(doc)


@router.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document_id: UUID,
    current_user: User = Depends(require_roles("admin")),
    db: AsyncSession = Depends(get_db),
) -> Response:
    result = await db.execute(
        select(Document).where(
            Document.id == document_id,
            Document.organization_id == current_user.organization_id,
        )
    )
    doc = result.scalar_one_or_none()
    if doc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found",
        )

    storage_path = doc.storage_path
    await db.delete(doc)
    await db.commit()

    if storage_path:
        try:
            Path(storage_path).unlink(missing_ok=True)
        except OSError:
            pass

    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/rag/query", response_model=RagQueryResponse, status_code=status.HTTP_200_OK)
async def rag_query(
    payload: RagQueryRequest,
    current_user: User = Depends(require_roles("admin", "agent", "customer")),
    db: AsyncSession = Depends(get_db),
) -> RagQueryResponse:
    return await answer_query(
        db=db,
        organization_id=current_user.organization_id,
        user_id=current_user.id,
        query=payload.query,
        top_k=payload.top_k,
    )
