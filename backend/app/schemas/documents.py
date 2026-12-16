from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

DocumentFileType = Literal["pdf", "docx", "xlsx", "markdown", "txt"]
DocumentStatus = Literal["pending", "processing", "completed", "failed"]


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    uploaded_by: UUID | None = None
    filename: str
    file_type: DocumentFileType
    content_hash: str
    storage_path: str
    status: DocumentStatus
    error_message: str | None = None
    chunk_count: int
    created_at: datetime
    updated_at: datetime


class RagQueryRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=4000)
    top_k: int = Field(default=5, ge=1, le=20)

    @field_validator("query")
    @classmethod
    def validate_query_non_empty(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("query must not be empty or whitespace")
        return stripped


class CitationOut(BaseModel):
    document_id: UUID
    filename: str
    chunk_id: UUID
    chunk_index: int
    excerpt: str
    score: float


class RagQueryResponse(BaseModel):
    query: str
    answer: str
    refused: bool
    citations: list[CitationOut]
    latency_ms: float
