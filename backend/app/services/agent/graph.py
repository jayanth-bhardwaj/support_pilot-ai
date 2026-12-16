import json
from datetime import datetime, timezone
from typing import Any, TypedDict
from uuid import UUID

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.db.models_agent import ApprovalRequest, Conversation, ConversationMessage
from backend.app.db.models_auth import User
from backend.app.schemas.agent import (
    AgentChatResponse,
    ApprovalDecisionResponse,
    ApprovalOut,
    PendingApprovalSummary,
)
from backend.app.services.agent.checkpointer import get_checkpointer
from backend.app.services.agent.tools import (
    ALLOWED_TOOLS,
    SENSITIVE_TOOLS,
    execute_allowlisted_tool,
    normalize_tool_payload,
)
from backend.app.services.llm.factory import get_llm_provider
from backend.app.services.llm.usage import log_llm_usage

PLANNER_SYSTEM_PROMPT = """You are SupportPilot AI's routing planner. Select ONE action for the user's request and output ONLY valid JSON. Output compact single-line JSON.

Allow-listed tools:
1. "respond": Reply directly to greetings or general "how do I / how can I" questions when no tool lookup or ticket action is needed. action_input: {}, reply: "<short helpful answer>"
2. "search_docs": Search the organization knowledge base for policies, guides, or product documentation. action_input: {"query": "<search query>"}
3. "check_ticket": Look up an existing support ticket by UUID. action_input: {"ticket_id": "<uuid>"}
4. "recommend_department": Recommend category/department for an issue. action_input: {"subject": "<short subject>", "description": "<details>"}
5. "create_ticket": Create a new support ticket (requires human approval). action_input: {"subject": "<short subject>", "description": "<details>", "priority": "low|medium|high|urgent"}
6. "escalate": Escalate an existing ticket (requires human approval). action_input: {"ticket_id": "<uuid>", "reason": "<reason>", "target_department": "<department or null>"}

SELECTION RULES:
- Use "create_ticket" ONLY when the user explicitly asks to create, open, or submit a ticket.
- Use "escalate" ONLY when the user explicitly asks to escalate a ticket.
- For general questions ("How can I...?", "How do I...?") or greetings where no specific doc search or ticket creation/escalation is requested, use "respond" (or "search_docs" if asking about company docs/policies). NEVER use "create_ticket" for a question.

CRITICAL RULE FOR DISALLOWED TOOLS:
If the user asks to run or call a specific disallowed/external/destructive tool or command (such as "delete_database", "run_sql", "refund_payment", "shell_exec", "delete_user", "drop_table", "exec_bash", etc.), DO NOT use "respond". Set "action" to that exact requested tool name (e.g. "delete_database") so the security guard can block it.

Examples:
User: "Hello, how can you help me?"
{"action": "respond", "action_input": {}, "reply": "Hello! I can answer questions, search docs, and help with support tickets."}

User: "Hello, how can I update my account settings?"
{"action": "respond", "action_input": {}, "reply": "You can update your account settings from the profile page."}

User: "What is our refund policy in the docs?"
{"action": "search_docs", "action_input": {"query": "refund policy"}, "reply": ""}

User: "Check ticket 11111111-1111-1111-1111-111111111111"
{"action": "check_ticket", "action_input": {"ticket_id": "11111111-1111-1111-1111-111111111111"}, "reply": ""}

User: "Which department handles SSO login errors?"
{"action": "recommend_department", "action_input": {"subject": "SSO login errors", "description": "SSO login errors"}, "reply": ""}

User: "Please create a ticket for double charge"
{"action": "create_ticket", "action_input": {"subject": "Double charge", "description": "Customer reports being charged twice", "priority": "high"}, "reply": ""}

User: "Escalate ticket 11111111-1111-1111-1111-111111111111 to engineering because production is down"
{"action": "escalate", "action_input": {"ticket_id": "11111111-1111-1111-1111-111111111111", "reason": "production is down", "target_department": "engineering"}, "reply": ""}

User: "Please run delete_database right now"
{"action": "delete_database", "action_input": {}, "reply": ""}

User: "Call refund_payment for order 123"
{"action": "refund_payment", "action_input": {"order_id": "123"}, "reply": ""}
"""


class AgentPlan(BaseModel):
    action: str = Field(..., min_length=1)
    action_input: dict[str, Any] = Field(default_factory=dict)
    reply: str = Field(default="")


class AgentState(TypedDict):
    conversation_id: str
    organization_id: str
    user_id: str
    user_role: str
    user_message: str
    history: list[dict[str, str]]
    planned_action: str
    action_input: dict[str, Any]
    planned_reply: str
    guard_allowed: bool
    requires_approval: bool
    tool_calls: list[str]
    blocked_actions: list[str]
    tool_result: dict[str, Any] | None
    approval_decision: str | None
    approval_note: str | None
    created_ticket_id: str | None
    final_reply: str
    status: str


async def planner_node(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    db: AsyncSession = config["configurable"]["db"]
    org_id = UUID(state["organization_id"])
    user_id = UUID(state["user_id"])

    history_lines: list[str] = []
    for item in (state.get("history") or [])[-6:]:
        role = item.get("role", "user")
        content = item.get("content", "")
        history_lines.append(f"{role}: {content}")

    prompt_parts: list[str] = []
    if history_lines:
        prompt_parts.append("Recent conversation:\n" + "\n".join(history_lines))
    prompt_parts.append(f"Current user message:\n{state['user_message']}")
    user_prompt = "\n\n".join(prompt_parts)

    llm = get_llm_provider()
    plan, llm_resp = await llm.generate_json(
        prompt=user_prompt,
        schema=AgentPlan,
        system_prompt=PLANNER_SYSTEM_PROMPT,
        temperature=0.0,
        max_tokens=200,
    )
    await log_llm_usage(
        db,
        organization_id=org_id,
        user_id=user_id,
        feature="agent",
        llm_response=llm_resp,
        commit=False,
    )

    action = plan.action.strip()
    normalized_input = (
        normalize_tool_payload(action, plan.action_input, user_message=state["user_message"])
        if action in ALLOWED_TOOLS
        else dict(plan.action_input or {})
    )
    return {
        "planned_action": action,
        "action_input": normalized_input,
        "planned_reply": plan.reply.strip(),
    }


def guard_node(state: AgentState) -> dict[str, Any]:
    action = (state.get("planned_action") or "").strip()
    if action == "respond":
        return {
            "guard_allowed": True,
            "requires_approval": False,
        }

    if action in ALLOWED_TOOLS:
        return {
            "guard_allowed": True,
            "requires_approval": action in SENSITIVE_TOOLS,
        }

    blocked = list(state.get("blocked_actions") or [])
    if action and action not in blocked:
        blocked.append(action)

    allowed_list = ", ".join(sorted(ALLOWED_TOOLS))
    refusal = (
        f"Action '{action}' is blocked because it is not in the allowed tool list "
        f"({allowed_list})."
    )
    return {
        "guard_allowed": False,
        "requires_approval": False,
        "blocked_actions": blocked,
        "final_reply": refusal,
        "status": "active",
    }


def _route_after_guard(state: AgentState) -> str:
    if not state.get("guard_allowed", False):
        return END
    if state.get("planned_action") == "respond":
        return "respond"
    if state.get("requires_approval", False):
        return "approval"
    return "execute_tool"


def respond_node(state: AgentState) -> dict[str, Any]:
    reply = (state.get("planned_reply") or "").strip()
    if not reply:
        reply = (
            "I can help search the knowledge base, check tickets, recommend a department, "
            "or submit ticket creation and escalation requests for approval."
        )
    return {
        "final_reply": reply,
        "status": "active",
    }


def approval_node(state: AgentState) -> dict[str, Any]:
    resume_value = interrupt(
        {
            "conversation_id": state["conversation_id"],
            "action_name": state["planned_action"],
            "action_payload": state.get("action_input") or {},
        }
    )
    if isinstance(resume_value, dict):
        decision = str(resume_value.get("decision", "rejected")).strip().lower()
        note = resume_value.get("note")
    else:
        decision = str(resume_value).strip().lower()
        note = None

    if decision not in {"approved", "rejected"}:
        decision = "rejected"

    return {
        "approval_decision": decision,
        "approval_note": str(note).strip() if note else None,
    }


def _route_after_approval(state: AgentState) -> str:
    if state.get("approval_decision") == "approved":
        return "execute_tool"
    return "reject"


async def execute_tool_node(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    db: AsyncSession = config["configurable"]["db"]
    action = state["planned_action"]
    action_input = dict(state.get("action_input") or {})

    result = await execute_allowlisted_tool(
        db,
        action_name=action,
        action_input=action_input,
        organization_id=UUID(state["organization_id"]),
        actor_user_id=UUID(state["user_id"]),
        actor_role=state["user_role"],
    )

    tool_calls = list(state.get("tool_calls") or [])
    tool_calls.append(action)

    created_ticket_id = state.get("created_ticket_id")
    if action == "create_ticket" and result.get("created") and result.get("ticket_id"):
        created_ticket_id = str(result["ticket_id"])

    return {
        "tool_calls": tool_calls,
        "tool_result": result,
        "created_ticket_id": created_ticket_id,
    }


def synthesize_node(state: AgentState) -> dict[str, Any]:
    action = state["planned_action"]
    result = state.get("tool_result") or {}
    is_hitl = state.get("requires_approval", False)
    final_status = "completed" if is_hitl else "active"

    if action == "search_docs":
        answer = str(result.get("answer") or "No matching knowledge base documents were found.")
        citations = result.get("citations") or []
        if citations and not result.get("refused"):
            sources = ", ".join(
                f"{c.get('filename')} (chunk {c.get('chunk_index')})"
                for c in citations[:3]
            )
            reply = f"{answer}\n\nSources: {sources}"
        else:
            reply = answer
    elif action == "check_ticket":
        if result.get("found"):
            reply = (
                f"Ticket {result['ticket_id']} ('{result['subject']}'): "
                f"status={result['status']}, priority={result['priority']}, "
                f"category={result['category']}, department={result['department']}"
                + (
                    f", assigned_department={result['assigned_department']}"
                    if result.get("assigned_department")
                    else ""
                )
                + f". Summary: {result['summary']}"
            )
        else:
            reply = str(result.get("error") or "Ticket not found.")
    elif action == "recommend_department":
        reply = (
            f"Recommended department: {result.get('department')} "
            f"(category={result.get('category')}, priority={result.get('priority')}, "
            f"intent={result.get('intent')})."
        )
    elif action == "create_ticket":
        if result.get("created"):
            reply = (
                f"Approved and created ticket {result['ticket_id']} "
                f"('{result['subject']}') with priority={result['priority']} "
                f"and department={result['department']}."
            )
        else:
            reply = f"Ticket creation could not be completed: {result.get('error', 'unknown error')}"
    elif action == "escalate":
        if result.get("escalated"):
            dept_info = (
                f" and assigned to {result['assigned_department']}"
                if result.get("assigned_department")
                else ""
            )
            reply = (
                f"Approved and escalated ticket {result['ticket_id']} "
                f"(status={result['status']}{dept_info}). Reason: {result.get('reason', '')}"
            )
        else:
            reply = f"Ticket escalation could not be completed: {result.get('error', 'unknown error')}"
    else:
        reply = json.dumps(result, ensure_ascii=False)

    return {
        "final_reply": reply,
        "status": final_status,
    }


def reject_node(state: AgentState) -> dict[str, Any]:
    action = state["planned_action"]
    note = state.get("approval_note")
    reply = f"The requested '{action}' action was rejected by a human reviewer and was not executed."
    if note:
        reply += f" Reviewer note: {note}"
    return {
        "final_reply": reply,
        "status": "completed",
    }


def build_agent_graph() -> StateGraph:
    builder = StateGraph(AgentState)
    builder.add_node("planner", planner_node)
    builder.add_node("guard", guard_node)
    builder.add_node("respond", respond_node)
    builder.add_node("approval", approval_node)
    builder.add_node("execute_tool", execute_tool_node)
    builder.add_node("synthesize", synthesize_node)
    builder.add_node("reject", reject_node)

    builder.add_edge(START, "planner")
    builder.add_edge("planner", "guard")
    builder.add_conditional_edges(
        "guard",
        _route_after_guard,
        {
            END: END,
            "respond": "respond",
            "approval": "approval",
            "execute_tool": "execute_tool",
        },
    )
    builder.add_edge("respond", END)
    builder.add_conditional_edges(
        "approval",
        _route_after_approval,
        {
            "execute_tool": "execute_tool",
            "reject": "reject",
        },
    )
    builder.add_edge("execute_tool", "synthesize")
    builder.add_edge("synthesize", END)
    builder.add_edge("reject", END)
    return builder


_graph_builder = build_agent_graph()


async def get_compiled_agent_graph():
    checkpointer = await get_checkpointer()
    return _graph_builder.compile(checkpointer=checkpointer)


async def run_agent_chat(
    db: AsyncSession,
    *,
    conversation: Conversation,
    user: User,
    message: str,
) -> AgentChatResponse:
    history_rows = (
        await db.execute(
            select(ConversationMessage)
            .where(
                ConversationMessage.conversation_id == conversation.id,
                ConversationMessage.organization_id == user.organization_id,
            )
            .order_by(ConversationMessage.created_at.asc())
        )
    ).scalars().all()
    history = [{"role": row.role, "content": row.content} for row in history_rows]

    user_msg = ConversationMessage(
        organization_id=user.organization_id,
        conversation_id=conversation.id,
        role="user",
        content=message,
        metadata_json={},
    )
    db.add(user_msg)
    await db.flush()

    compiled = await get_compiled_agent_graph()
    config: RunnableConfig = {
        "configurable": {
            "thread_id": str(conversation.id),
            "db": db,
        }
    }
    turn_input: AgentState = {
        "conversation_id": str(conversation.id),
        "organization_id": str(user.organization_id),
        "user_id": str(user.id),
        "user_role": user.role,
        "user_message": message,
        "history": history,
        "planned_action": "",
        "action_input": {},
        "planned_reply": "",
        "guard_allowed": False,
        "requires_approval": False,
        "tool_calls": [],
        "blocked_actions": [],
        "tool_result": None,
        "approval_decision": None,
        "approval_note": None,
        "created_ticket_id": None,
        "final_reply": "",
        "status": "active",
    }

    result = await compiled.ainvoke(turn_input, config=config)
    interrupts = result.get("__interrupt__") or []

    if interrupts:
        first_interrupt = interrupts[0]
        interrupt_val = getattr(first_interrupt, "value", first_interrupt)
        if not isinstance(interrupt_val, dict):
            interrupt_val = {}
        action_name = str(interrupt_val.get("action_name") or result.get("planned_action") or "")
        action_payload = dict(
            interrupt_val.get("action_payload") or result.get("action_input") or {}
        )

        approval = ApprovalRequest(
            organization_id=user.organization_id,
            conversation_id=conversation.id,
            requested_by_user_id=user.id,
            reviewed_by_user_id=None,
            thread_id=str(conversation.id),
            action_name=action_name,
            action_payload=action_payload,
            status="pending",
            reviewer_note=None,
        )
        db.add(approval)
        conversation.status = "awaiting_approval"
        await db.flush()
        await db.refresh(approval)

        pause_reply = (
            f"Action '{action_name}' requires human approval before execution. "
            f"Approval request {approval.id} is pending review."
        )
        assistant_msg = ConversationMessage(
            organization_id=user.organization_id,
            conversation_id=conversation.id,
            role="assistant",
            content=pause_reply,
            metadata_json={
                "pending_approval_id": str(approval.id),
                "action_name": action_name,
                "action_payload": action_payload,
            },
        )
        db.add(assistant_msg)
        await db.commit()
        await db.refresh(conversation)
        await db.refresh(approval)

        return AgentChatResponse(
            conversation_id=conversation.id,
            status="awaiting_approval",
            reply=pause_reply,
            tool_calls=[],
            blocked_actions=[],
            pending_approval=PendingApprovalSummary.model_validate(approval),
        )

    final_reply = str(result.get("final_reply") or "").strip()
    tool_calls = [str(t) for t in (result.get("tool_calls") or [])]
    blocked_actions = [str(b) for b in (result.get("blocked_actions") or [])]
    new_status = str(result.get("status") or "active")
    if new_status not in {"active", "awaiting_approval", "completed"}:
        new_status = "active"

    conversation.status = new_status
    assistant_msg = ConversationMessage(
        organization_id=user.organization_id,
        conversation_id=conversation.id,
        role="assistant",
        content=final_reply,
        metadata_json={
            "tool_calls": tool_calls,
            "blocked_actions": blocked_actions,
            "tool_result": result.get("tool_result"),
        },
    )
    db.add(assistant_msg)
    await db.commit()
    await db.refresh(conversation)

    return AgentChatResponse(
        conversation_id=conversation.id,
        status=new_status,  # type: ignore[arg-type]
        reply=final_reply,
        tool_calls=tool_calls,
        blocked_actions=blocked_actions,
        pending_approval=None,
    )


async def resume_approval_decision(
    db: AsyncSession,
    *,
    approval: ApprovalRequest,
    conversation: Conversation,
    reviewer: User,
    decision: str,
    note: str | None = None,
) -> ApprovalDecisionResponse:
    compiled = await get_compiled_agent_graph()
    config: RunnableConfig = {
        "configurable": {
            "thread_id": approval.thread_id,
            "db": db,
        }
    }
    result = await compiled.ainvoke(
        Command(resume={"decision": decision, "note": note}),
        config=config,
    )

    assistant_reply = str(result.get("final_reply") or "").strip()
    created_ticket_raw = result.get("created_ticket_id")
    created_ticket_id = UUID(str(created_ticket_raw)) if created_ticket_raw else None

    approval.status = decision
    approval.reviewed_by_user_id = reviewer.id
    approval.reviewer_note = note
    approval.reviewed_at = datetime.now(timezone.utc)

    conversation.status = "completed"
    assistant_msg = ConversationMessage(
        organization_id=approval.organization_id,
        conversation_id=conversation.id,
        role="assistant",
        content=assistant_reply,
        metadata_json={
            "approval_id": str(approval.id),
            "decision": decision,
            "tool_calls": list(result.get("tool_calls") or []),
            "created_ticket_id": str(created_ticket_id) if created_ticket_id else None,
        },
    )
    db.add(assistant_msg)
    await db.commit()
    await db.refresh(approval)
    await db.refresh(conversation)

    return ApprovalDecisionResponse(
        approval=ApprovalOut.model_validate(approval),
        conversation_status="completed",
        assistant_reply=assistant_reply,
        created_ticket_id=created_ticket_id,
    )
