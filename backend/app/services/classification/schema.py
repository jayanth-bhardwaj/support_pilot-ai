from typing import Literal, get_args

from pydantic import BaseModel, Field

Category = Literal[
    "billing",
    "technical_bug",
    "account_access",
    "feature_request",
    "security_privacy",
    "onboarding_usage",
]
Priority = Literal["low", "medium", "high", "urgent"]
Sentiment = Literal["positive", "neutral", "negative", "frustrated"]
Intent = Literal[
    "refund_request",
    "bug_report",
    "password_reset",
    "how_to_question",
    "plan_upgrade",
    "incident_escalation",
    "data_export",
]
Department = Literal[
    "billing_support",
    "engineering",
    "identity_access",
    "product",
    "security_ops",
    "customer_success",
]

CATEGORIES: tuple[str, ...] = get_args(Category)
PRIORITIES: tuple[str, ...] = get_args(Priority)
SENTIMENTS: tuple[str, ...] = get_args(Sentiment)
INTENTS: tuple[str, ...] = get_args(Intent)
DEPARTMENTS: tuple[str, ...] = get_args(Department)
CLASSIFICATION_FIELDS: tuple[str, ...] = (
    "category",
    "priority",
    "sentiment",
    "intent",
    "department",
)


class TicketClassification(BaseModel):
    category: Category
    priority: Priority
    sentiment: Sentiment
    intent: Intent
    department: Department
    summary: str = Field(..., min_length=1, max_length=500)
