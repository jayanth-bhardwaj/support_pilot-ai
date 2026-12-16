from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend.app.core.deps import require_roles
from backend.app.db.models_agent import ApprovalRequest, Conversation
from backend.app.db.models_auth import User
from backend.app.db.session import get_db
from backend.app.schemas.agent import (
    AgentChatRequest,
    AgentChatResponse,
    ApprovalDecisionRequest,
    ApprovalDecisionResponse,
    ApprovalOut,
    ConversationDetailOut,
    ConversationOut,
)
from backend.app.services.agent.graph import resume_approval_decision, run_agent_chat

router = APIRouter(prefix="/api/v1", tags=["agent"])


@router.post("/agent/chat", response_model=AgentChatResponse, status_code=status.HTTP_200_OK)
async def agent_chat(
    payload: AgentChatRequest,
    current_user: User = Depends(require_roles("admin", "agent", "customer")),
    db: AsyncSession = Depends(get_db),
) -> AgentChatResponse:
    if payload.organization_id is not None and payload.organization_id != current_user.organization_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot access agent conversations in another organization",
        )

    clean_message = payload.message.strip()
    if not clean_message:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Message must not be blank",
        )

    if payload.conversation_id is not None:
        result = await db.execute(
            select(Conversation).where(
                Conversation.id == payload.conversation_id,
                Conversation.organization_id == current_user.organization_id,
            )
        )
        conversation = result.scalar_one_or_none()
        if conversation is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Conversation not found",
            )
        if current_user.role == "customer" and conversation.user_id != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Customers can only access their own conversations",
            )
        if conversation.status == "awaiting_approval":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Conversation is awaiting human approval for a pending action",
            )
    else:
        title = clean_message[:80] if clean_message else "Support Conversation"
        conversation = Conversation(
            organization_id=current_user.organization_id,
            user_id=current_user.id,
            title=title,
            status="active",
        )
        db.add(conversation)
        await db.flush()
        await db.refresh(conversation)

    return await run_agent_chat(
        db,
        conversation=conversation,
        user=current_user,
        message=clean_message,
    )


@router.get("/agent/conversations", response_model=list[ConversationOut], status_code=status.HTTP_200_OK)
async def list_conversations(
    current_user: User = Depends(require_roles("admin", "agent", "customer")),
    db: AsyncSession = Depends(get_db),
) -> list[ConversationOut]:
    stmt = select(Conversation).where(Conversation.organization_id == current_user.organization_id)
    if current_user.role == "customer":
        stmt = stmt.where(Conversation.user_id == current_user.id)
    stmt = stmt.order_by(Conversation.updated_at.desc(), Conversation.created_at.desc())

    rows = (await db.execute(stmt)).scalars().all()
    return [ConversationOut.model_validate(row) for row in rows]


@router.get(
    "/agent/conversations/{conversation_id}",
    response_model=ConversationDetailOut,
    status_code=status.HTTP_200_OK,
)
async def get_conversation(
    conversation_id: UUID,
    current_user: User = Depends(require_roles("admin", "agent", "customer")),
    db: AsyncSession = Depends(get_db),
) -> ConversationDetailOut:
    result = await db.execute(
        select(Conversation)
        .options(
            selectinload(Conversation.messages),
            selectinload(Conversation.approvals),
        )
        .where(
            Conversation.id == conversation_id,
            Conversation.organization_id == current_user.organization_id,
        )
    )
    conversation = result.scalar_one_or_none()
    if conversation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found",
        )
    if current_user.role == "customer" and conversation.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Customers can only view their own conversations",
        )
    return ConversationDetailOut.model_validate(conversation)


@router.get("/approvals", response_model=list[ApprovalOut], status_code=status.HTTP_200_OK)
async def list_approvals(
    current_user: User = Depends(require_roles("admin", "agent", "customer")),
    db: AsyncSession = Depends(get_db),
) -> list[ApprovalOut]:
    stmt = select(ApprovalRequest).where(
        ApprovalRequest.organization_id == current_user.organization_id
    )
    if current_user.role == "customer":
        stmt = stmt.where(ApprovalRequest.requested_by_user_id == current_user.id)
    stmt = stmt.order_by(ApprovalRequest.created_at.desc())

    rows = (await db.execute(stmt)).scalars().all()
    return [ApprovalOut.model_validate(row) for row in rows]


@router.post(
    "/approvals/{approval_id}/decision",
    response_model=ApprovalDecisionResponse,
    status_code=status.HTTP_200_OK,
)
async def decide_approval(
    approval_id: UUID,
    payload: ApprovalDecisionRequest,
    current_user: User = Depends(require_roles("admin", "agent")),
    db: AsyncSession = Depends(get_db),
) -> ApprovalDecisionResponse:
    result = await db.execute(
        select(ApprovalRequest)
        .where(
            ApprovalRequest.id == approval_id,
            ApprovalRequest.organization_id == current_user.organization_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    approval = result.scalar_one_or_none()
    if approval is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Approval request not found",
        )

    if approval.status != "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Approval request has already been {approval.status}",
        )

    conv_result = await db.execute(
        select(Conversation)
        .where(
            Conversation.id == approval.conversation_id,
            Conversation.organization_id == current_user.organization_id,
        )
        .execution_options(populate_existing=True)
    )
    conversation = conv_result.scalar_one_or_none()
    if conversation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Associated conversation not found",
        )

    return await resume_approval_decision(
        db,
        approval=approval,
        conversation=conversation,
        reviewer=current_user,
        decision=payload.decision,
        note=payload.note,
    )
