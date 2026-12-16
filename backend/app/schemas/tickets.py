from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from backend.app.services.classification.schema import (
    Category,
    Department,
    Intent,
    Priority,
    Sentiment,
)

TicketStatus = Literal["open", "in_progress", "escalated", "resolved", "closed"]
ClassifierMethod = Literal["sklearn", "llm"]


class TicketCreate(BaseModel):
    subject: str = Field(..., min_length=1, max_length=255)
    description: str = Field(..., min_length=1, max_length=10000)
    classifier: ClassifierMethod = "sklearn"
    organization_id: UUID | None = None


class TicketUpdate(BaseModel):
    status: TicketStatus | None = None
    assigned_department: str | None = Field(default=None, max_length=64)


class TicketClassifyRequest(BaseModel):
    subject: str = Field(..., min_length=1, max_length=255)
    description: str = Field(..., min_length=1, max_length=10000)
    method: ClassifierMethod = "sklearn"


class TicketOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    created_by_user_id: UUID | None = None
    subject: str
    description: str
    status: TicketStatus
    category: Category
    priority: Priority
    sentiment: Sentiment
    intent: Intent
    department: Department
    summary: str
    classifier_source: ClassifierMethod
    assigned_department: str | None = None
    created_at: datetime
    updated_at: datetime
