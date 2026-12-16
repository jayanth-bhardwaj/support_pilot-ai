import asyncio
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.db.models_tickets import Ticket
from backend.app.services.classification.schema import PRIORITIES
from backend.app.services.classification.sklearn_clf import classify_ticket_sklearn
from backend.app.services.rag import answer_query

ALLOWED_TOOLS: frozenset[str] = frozenset(
    {
        "search_docs",
        "check_ticket",
        "recommend_department",
        "create_ticket",
        "escalate",
    }
)
SENSITIVE_TOOLS: frozenset[str] = frozenset({"create_ticket", "escalate"})
READ_ONLY_TOOLS: frozenset[str] = ALLOWED_TOOLS - SENSITIVE_TOOLS


def normalize_tool_payload(
    action_name: str,
    action_input: dict[str, Any] | None,
    *,
    user_message: str = "",
) -> dict[str, Any]:
    raw = dict(action_input or {})
    if action_name == "search_docs":
        query = str(
            raw.get("query")
            or raw.get("q")
            or raw.get("question")
            or raw.get("search_query")
            or user_message
        ).strip()
        return {"query": query}

    if action_name == "check_ticket":
        ticket_id = str(raw.get("ticket_id") or raw.get("id") or "").strip()
        return {"ticket_id": ticket_id}

    if action_name == "recommend_department":
        subject = str(raw.get("subject") or raw.get("title") or user_message[:120]).strip()
        description = str(
            raw.get("description") or raw.get("details") or raw.get("body") or user_message
        ).strip()
        return {"subject": subject, "description": description}

    if action_name == "create_ticket":
        subject = str(
            raw.get("subject") or raw.get("title") or user_message[:120] or "Support Request"
        ).strip()[:255]
        description = str(
            raw.get("description") or raw.get("details") or raw.get("body") or user_message or subject
        ).strip()
        priority_val = raw.get("priority")
        priority = str(priority_val).strip().lower() if priority_val else None
        if priority not in PRIORITIES:
            priority = None
        return {
            "subject": subject,
            "description": description,
            "priority": priority,
        }

    if action_name == "escalate":
        ticket_id = str(raw.get("ticket_id") or raw.get("id") or "").strip()
        reason = str(
            raw.get("reason") or raw.get("note") or raw.get("details") or user_message or "Escalation requested"
        ).strip()
        dept_val = raw.get("target_department") or raw.get("assigned_department") or raw.get("department")
        target_department = str(dept_val).strip()[:64] if dept_val else None
        return {
            "ticket_id": ticket_id,
            "reason": reason,
            "target_department": target_department,
        }

    return raw


async def tool_search_docs(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID | None,
    query: str,
) -> dict[str, Any]:
    clean_query = query.strip()
    if not clean_query:
        return {"answer": "No search query was provided.", "refused": True, "citations": []}

    rag_resp = await answer_query(
        db,
        organization_id=organization_id,
        user_id=user_id,
        query=clean_query,
    )
    return {
        "answer": rag_resp.answer,
        "refused": rag_resp.refused,
        "citations": [c.model_dump(mode="json") for c in rag_resp.citations],
        "latency_ms": rag_resp.latency_ms,
    }


async def tool_check_ticket(
    db: AsyncSession,
    *,
    organization_id: UUID,
    requester_user_id: UUID,
    requester_role: str,
    ticket_id: str,
) -> dict[str, Any]:
    try:
        ticket_uuid = UUID(str(ticket_id).strip())
    except (ValueError, TypeError):
        return {"found": False, "error": f"Invalid ticket_id '{ticket_id}'."}

    result = await db.execute(
        select(Ticket).where(
            Ticket.id == ticket_uuid,
            Ticket.organization_id == organization_id,
        )
    )
    ticket = result.scalar_one_or_none()
    if ticket is None:
        return {"found": False, "error": "Ticket not found."}

    if requester_role == "customer" and ticket.created_by_user_id != requester_user_id:
        return {
            "found": False,
            "error": "Permission denied: customers can only check their own tickets.",
        }

    return {
        "found": True,
        "ticket_id": str(ticket.id),
        "subject": ticket.subject,
        "description": ticket.description,
        "status": ticket.status,
        "category": ticket.category,
        "priority": ticket.priority,
        "sentiment": ticket.sentiment,
        "intent": ticket.intent,
        "department": ticket.department,
        "assigned_department": ticket.assigned_department,
        "summary": ticket.summary,
    }


async def tool_recommend_department(
    *,
    subject: str,
    description: str,
) -> dict[str, Any]:
    clean_subject = subject.strip() or "Support Request"
    clean_description = description.strip() or clean_subject
    classification = await asyncio.to_thread(
        classify_ticket_sklearn,
        clean_subject,
        clean_description,
    )
    return {
        "department": classification.department,
        "category": classification.category,
        "priority": classification.priority,
        "sentiment": classification.sentiment,
        "intent": classification.intent,
        "summary": classification.summary,
    }


async def tool_create_ticket(
    db: AsyncSession,
    *,
    organization_id: UUID,
    requested_by_user_id: UUID,
    subject: str,
    description: str,
    priority: str | None = None,
) -> dict[str, Any]:
    clean_subject = (subject.strip() or "Support Request")[:255]
    clean_description = description.strip() or clean_subject
    classification = await asyncio.to_thread(
        classify_ticket_sklearn,
        clean_subject,
        clean_description,
    )
    effective_priority = (
        priority.strip().lower()
        if priority and priority.strip().lower() in PRIORITIES
        else classification.priority
    )

    ticket = Ticket(
        organization_id=organization_id,
        created_by_user_id=requested_by_user_id,
        subject=clean_subject,
        description=clean_description,
        status="open",
        category=classification.category,
        priority=effective_priority,
        sentiment=classification.sentiment,
        intent=classification.intent,
        department=classification.department,
        summary=classification.summary,
        classifier_source="sklearn",
        assigned_department=None,
    )
    db.add(ticket)
    await db.flush()
    await db.refresh(ticket)
    return {
        "created": True,
        "ticket_id": str(ticket.id),
        "subject": ticket.subject,
        "status": ticket.status,
        "category": ticket.category,
        "priority": ticket.priority,
        "department": ticket.department,
        "summary": ticket.summary,
    }


async def tool_escalate(
    db: AsyncSession,
    *,
    organization_id: UUID,
    requested_by_user_id: UUID,
    requested_by_role: str,
    ticket_id: str,
    reason: str,
    target_department: str | None = None,
) -> dict[str, Any]:
    try:
        ticket_uuid = UUID(str(ticket_id).strip())
    except (ValueError, TypeError):
        return {"escalated": False, "error": f"Invalid ticket_id '{ticket_id}'."}

    result = await db.execute(
        select(Ticket).where(
            Ticket.id == ticket_uuid,
            Ticket.organization_id == organization_id,
        )
    )
    ticket = result.scalar_one_or_none()
    if ticket is None:
        return {"escalated": False, "error": "Ticket not found."}

    if requested_by_role == "customer" and ticket.created_by_user_id != requested_by_user_id:
        return {
            "escalated": False,
            "error": "Permission denied: customers can only escalate their own tickets.",
        }

    ticket.status = "escalated"
    if target_department and target_department.strip():
        ticket.assigned_department = target_department.strip()[:64]

    await db.flush()
    await db.refresh(ticket)
    return {
        "escalated": True,
        "ticket_id": str(ticket.id),
        "status": ticket.status,
        "assigned_department": ticket.assigned_department,
        "reason": reason.strip(),
    }


async def execute_allowlisted_tool(
    db: AsyncSession,
    *,
    action_name: str,
    action_input: dict[str, Any],
    organization_id: UUID,
    actor_user_id: UUID,
    actor_role: str,
) -> dict[str, Any]:
    if action_name not in ALLOWED_TOOLS:
        raise ValueError(f"Tool '{action_name}' is not in ALLOWED_TOOLS")

    if action_name == "search_docs":
        return await tool_search_docs(
            db,
            organization_id=organization_id,
            user_id=actor_user_id,
            query=str(action_input.get("query", "")),
        )

    if action_name == "check_ticket":
        return await tool_check_ticket(
            db,
            organization_id=organization_id,
            requester_user_id=actor_user_id,
            requester_role=actor_role,
            ticket_id=str(action_input.get("ticket_id", "")),
        )

    if action_name == "recommend_department":
        return await tool_recommend_department(
            subject=str(action_input.get("subject", "")),
            description=str(action_input.get("description", "")),
        )

    if action_name == "create_ticket":
        return await tool_create_ticket(
            db,
            organization_id=organization_id,
            requested_by_user_id=actor_user_id,
            subject=str(action_input.get("subject", "")),
            description=str(action_input.get("description", "")),
            priority=action_input.get("priority"),
        )

    if action_name == "escalate":
        return await tool_escalate(
            db,
            organization_id=organization_id,
            requested_by_user_id=actor_user_id,
            requested_by_role=actor_role,
            ticket_id=str(action_input.get("ticket_id", "")),
            reason=str(action_input.get("reason", "")),
            target_department=action_input.get("target_department"),
        )

    raise ValueError(f"Unhandled allow-listed tool '{action_name}'")
