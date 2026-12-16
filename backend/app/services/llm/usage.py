from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.db.models_usage import LLMUsageLog
from backend.app.services.llm.base import LLMResponse


async def log_llm_usage(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID | None,
    feature: str,
    llm_response: LLMResponse,
    commit: bool = False,
) -> LLMUsageLog:
    record = LLMUsageLog(
        organization_id=organization_id,
        user_id=user_id,
        feature=feature,
        provider=llm_response.provider,
        model=llm_response.model,
        prompt_tokens=llm_response.prompt_tokens,
        completion_tokens=llm_response.completion_tokens,
        total_tokens=llm_response.total_tokens,
        estimated_cost_usd=llm_response.estimated_cost_usd,
        latency_ms=llm_response.latency_ms,
    )
    db.add(record)
    if commit:
        await db.commit()
        await db.refresh(record)
    else:
        await db.flush()
    return record
