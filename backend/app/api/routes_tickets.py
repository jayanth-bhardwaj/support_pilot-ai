import asyncio
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.deps import require_roles
from backend.app.db.models_auth import User
from backend.app.db.models_tickets import Ticket
from backend.app.db.session import get_db
from backend.app.schemas.tickets import (
    TicketClassifyRequest,
    TicketCreate,
    TicketOut,
    TicketUpdate,
)
from backend.app.services.classification.llm_clf import classify_ticket_llm
from backend.app.services.classification.schema import TicketClassification
from backend.app.services.classification.sklearn_clf import classify_ticket_sklearn

router = APIRouter(prefix="/api/v1/tickets", tags=["tickets"])


@router.post("", response_model=TicketOut, status_code=status.HTTP_201_CREATED)
async def create_ticket(
    payload: TicketCreate,
    current_user: User = Depends(require_roles("admin", "agent", "customer")),
    db: AsyncSession = Depends(get_db),
) -> TicketOut:
    if payload.organization_id is not None and payload.organization_id != current_user.organization_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot create tickets in another organization",
        )

    subject = payload.subject.strip()
    description = payload.description.strip()
    if not subject or not description:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Subject and description must not be blank",
        )

    if payload.classifier == "llm":
        classification, _ = await classify_ticket_llm(
            subject,
            description,
            db=db,
            organization_id=current_user.organization_id,
            user_id=current_user.id,
            commit=False,
        )
    else:
        classification = await asyncio.to_thread(classify_ticket_sklearn, subject, description)

    ticket = Ticket(
        organization_id=current_user.organization_id,
        created_by_user_id=current_user.id,
        subject=subject,
        description=description,
        status="open",
        category=classification.category,
        priority=classification.priority,
        sentiment=classification.sentiment,
        intent=classification.intent,
        department=classification.department,
        summary=classification.summary,
        classifier_source=payload.classifier,
        assigned_department=None,
    )
    db.add(ticket)
    await db.commit()
    await db.refresh(ticket)
    return TicketOut.model_validate(ticket)


@router.get("", response_model=list[TicketOut], status_code=status.HTTP_200_OK)
async def list_tickets(
    current_user: User = Depends(require_roles("admin", "agent", "customer")),
    db: AsyncSession = Depends(get_db),
) -> list[TicketOut]:
    stmt = select(Ticket).where(Ticket.organization_id == current_user.organization_id)
    if current_user.role == "customer":
        stmt = stmt.where(Ticket.created_by_user_id == current_user.id)
    stmt = stmt.order_by(Ticket.created_at.desc())

    result = await db.execute(stmt)
    tickets = result.scalars().all()
    return [TicketOut.model_validate(ticket) for ticket in tickets]


@router.post("/classify", response_model=TicketClassification, status_code=status.HTTP_200_OK)
async def classify_ticket(
    payload: TicketClassifyRequest,
    current_user: User = Depends(require_roles("admin", "agent", "customer")),
    db: AsyncSession = Depends(get_db),
) -> TicketClassification:
    subject = payload.subject.strip()
    description = payload.description.strip()
    if not subject or not description:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Subject and description must not be blank",
        )

    if payload.method == "llm":
        classification, _ = await classify_ticket_llm(
            subject,
            description,
            db=db,
            organization_id=current_user.organization_id,
            user_id=current_user.id,
            commit=True,
        )
        return classification

    return await asyncio.to_thread(classify_ticket_sklearn, subject, description)


@router.get("/{ticket_id}", response_model=TicketOut, status_code=status.HTTP_200_OK)
async def get_ticket(
    ticket_id: UUID,
    current_user: User = Depends(require_roles("admin", "agent", "customer")),
    db: AsyncSession = Depends(get_db),
) -> TicketOut:
    result = await db.execute(
        select(Ticket).where(
            Ticket.id == ticket_id,
            Ticket.organization_id == current_user.organization_id,
        )
    )
    ticket = result.scalar_one_or_none()
    if ticket is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ticket not found",
        )

    if current_user.role == "customer" and ticket.created_by_user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Customers can only view their own tickets",
        )

    return TicketOut.model_validate(ticket)


@router.patch("/{ticket_id}", response_model=TicketOut, status_code=status.HTTP_200_OK)
async def update_ticket(
    ticket_id: UUID,
    payload: TicketUpdate,
    current_user: User = Depends(require_roles("admin", "agent")),
    db: AsyncSession = Depends(get_db),
) -> TicketOut:
    result = await db.execute(
        select(Ticket).where(
            Ticket.id == ticket_id,
            Ticket.organization_id == current_user.organization_id,
        )
    )
    ticket = result.scalar_one_or_none()
    if ticket is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ticket not found",
        )

    if payload.status is not None:
        ticket.status = payload.status
    if "assigned_department" in payload.model_fields_set:
        ticket.assigned_department = payload.assigned_department

    await db.commit()
    await db.refresh(ticket)
    return TicketOut.model_validate(ticket)
