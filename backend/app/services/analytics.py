from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.db.models_agent import Conversation
from backend.app.db.models_rag import RagQueryLog
from backend.app.db.models_tickets import Ticket
from backend.app.db.models_usage import LLMUsageLog
from backend.app.schemas.analytics import (
    AdminDashboardMetrics,
    AnswerQualityOut,
    TokenUsageOut,
    TopQuestionOut,
    UnresolvedQueryOut,
)


async def get_admin_dashboard_metrics(
    db: AsyncSession,
    *,
    organization_id: UUID,
) -> AdminDashboardMetrics:
    total_conversations = int(
        (
            await db.execute(
                select(func.count(Conversation.id)).where(
                    Conversation.organization_id == organization_id
                )
            )
        ).scalar_one()
        or 0
    )

    tickets_generated = int(
        (
            await db.execute(
                select(func.count(Ticket.id)).where(
                    Ticket.organization_id == organization_id
                )
            )
        ).scalar_one()
        or 0
    )

    top_q_stmt = (
        select(
            RagQueryLog.query.label("query"),
            func.count(RagQueryLog.id).label("cnt"),
        )
        .where(RagQueryLog.organization_id == organization_id)
        .group_by(RagQueryLog.query)
        .order_by(func.count(RagQueryLog.id).desc(), RagQueryLog.query.asc())
        .limit(10)
    )
    top_q_rows = (await db.execute(top_q_stmt)).all()
    top_questions = [
        TopQuestionOut(query=str(row.query), count=int(row.cnt))
        for row in top_q_rows
    ]

    unresolved_rows = (
        await db.execute(
            select(
                RagQueryLog.id,
                RagQueryLog.query,
                RagQueryLog.top_score,
                RagQueryLog.created_at,
            )
            .where(
                RagQueryLog.organization_id == organization_id,
                RagQueryLog.refused.is_(True),
            )
            .order_by(RagQueryLog.created_at.desc())
            .limit(50)
        )
    ).all()
    unresolved_queries = [
        UnresolvedQueryOut(
            id=row.id,
            query=row.query,
            top_score=float(row.top_score) if row.top_score is not None else None,
            created_at=row.created_at,
        )
        for row in unresolved_rows
    ]

    rag_agg_row = (
        await db.execute(
            select(
                func.count(RagQueryLog.id).label("total_rag"),
                func.count(RagQueryLog.id)
                .filter(RagQueryLog.refused.is_(True))
                .label("refused_count"),
                func.avg(RagQueryLog.top_score).label("avg_top_score"),
                func.avg(RagQueryLog.latency_ms).label("avg_latency_ms"),
            ).where(RagQueryLog.organization_id == organization_id)
        )
    ).one()

    total_rag = int(rag_agg_row.total_rag or 0)
    unresolved_query_count = int(rag_agg_row.refused_count or 0)
    if total_rag > 0:
        grounded_count = total_rag - unresolved_query_count
        grounded_rate = grounded_count / total_rag
        refusal_rate = unresolved_query_count / total_rag
        avg_top_score = (
            float(rag_agg_row.avg_top_score)
            if rag_agg_row.avg_top_score is not None
            else None
        )
        average_latency_ms = float(rag_agg_row.avg_latency_ms or 0.0)
    else:
        grounded_rate = 0.0
        refusal_rate = 0.0
        avg_top_score = None
        average_latency_ms = 0.0

    usage_row = (
        await db.execute(
            select(
                func.coalesce(func.sum(LLMUsageLog.prompt_tokens), 0).label("prompt_tokens"),
                func.coalesce(func.sum(LLMUsageLog.completion_tokens), 0).label("completion_tokens"),
                func.coalesce(func.sum(LLMUsageLog.total_tokens), 0).label("total_tokens"),
                func.coalesce(func.sum(LLMUsageLog.estimated_cost_usd), 0.0).label("estimated_cost_usd"),
            ).where(LLMUsageLog.organization_id == organization_id)
        )
    ).one()

    token_usage = TokenUsageOut(
        prompt_tokens=int(usage_row.prompt_tokens or 0),
        completion_tokens=int(usage_row.completion_tokens or 0),
        total_tokens=int(usage_row.total_tokens or 0),
        estimated_cost_usd=float(usage_row.estimated_cost_usd or 0.0),
    )

    return AdminDashboardMetrics(
        organization_id=organization_id,
        total_conversations=total_conversations,
        tickets_generated=tickets_generated,
        top_questions=top_questions,
        unresolved_queries=unresolved_queries,
        unresolved_query_count=unresolved_query_count,
        ai_answer_quality=AnswerQualityOut(
            grounded_rate=grounded_rate,
            refusal_rate=refusal_rate,
            avg_top_score=avg_top_score,
        ),
        average_latency_ms=average_latency_ms,
        token_usage=token_usage,
    )
