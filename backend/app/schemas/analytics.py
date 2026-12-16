from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class TopQuestionOut(BaseModel):
    query: str
    count: int


class UnresolvedQueryOut(BaseModel):
    id: UUID
    query: str
    top_score: float | None = None
    created_at: datetime


class AnswerQualityOut(BaseModel):
    grounded_rate: float
    refusal_rate: float
    avg_top_score: float | None = None


class TokenUsageOut(BaseModel):
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    estimated_cost_usd: float


class AdminDashboardMetrics(BaseModel):
    organization_id: UUID
    total_conversations: int
    tickets_generated: int
    top_questions: list[TopQuestionOut] = Field(default_factory=list)
    unresolved_queries: list[UnresolvedQueryOut] = Field(default_factory=list)
    unresolved_query_count: int
    ai_answer_quality: AnswerQualityOut
    average_latency_ms: float
    token_usage: TokenUsageOut
