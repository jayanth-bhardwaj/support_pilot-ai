from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

ConversationStatus = Literal["active", "awaiting_approval", "completed"]
MessageRole = Literal["user", "assistant", "tool", "system"]
ApprovalActionName = Literal["create_ticket", "escalate"]
ApprovalStatus = Literal["pending", "approved", "rejected"]
ApprovalDecision = Literal["approved", "rejected"]


class AgentChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    conversation_id: UUID | None = None
    organization_id: UUID | None = None


class PendingApprovalSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    action_name: ApprovalActionName
    action_payload: dict[str, Any]
    status: ApprovalStatus


class AgentChatResponse(BaseModel):
    conversation_id: UUID
    status: ConversationStatus
    reply: str
    tool_calls: list[str] = Field(default_factory=list)
    blocked_actions: list[str] = Field(default_factory=list)
    pending_approval: PendingApprovalSummary | None = None


class ConversationMessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    conversation_id: UUID
    role: MessageRole
    content: str
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class ApprovalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    conversation_id: UUID
    requested_by_user_id: UUID
    reviewed_by_user_id: UUID | None = None
    thread_id: str
    action_name: ApprovalActionName
    action_payload: dict[str, Any]
    status: ApprovalStatus
    reviewer_note: str | None = None
    created_at: datetime
    reviewed_at: datetime | None = None


class ConversationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    user_id: UUID
    title: str
    status: ConversationStatus
    created_at: datetime
    updated_at: datetime


class ConversationDetailOut(ConversationOut):
    messages: list[ConversationMessageOut] = Field(default_factory=list)
    approvals: list[ApprovalOut] = Field(default_factory=list)


class ApprovalDecisionRequest(BaseModel):
    decision: ApprovalDecision
    note: str | None = Field(default=None, max_length=2000)


class ApprovalDecisionResponse(BaseModel):
    approval: ApprovalOut
    conversation_status: ConversationStatus
    assistant_reply: str
    created_ticket_id: UUID | None = None
