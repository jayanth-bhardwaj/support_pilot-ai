from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.services.classification.schema import TicketClassification
from backend.app.services.llm.base import LLMProvider, LLMResponse
from backend.app.services.llm.factory import get_llm_provider
from backend.app.services.llm.usage import log_llm_usage

CLASSIFICATION_SYSTEM_PROMPT = (
    "Classify the support ticket into JSON using ONLY the exact enum values for each field:\n"
    "- category: billing | technical_bug | account_access | feature_request | security_privacy | onboarding_usage\n"
    "- priority: low | medium | high | urgent\n"
    "- sentiment: positive | neutral | negative | frustrated\n"
    "- intent: refund_request | bug_report | password_reset | how_to_question | plan_upgrade | incident_escalation | data_export\n"
    "- department: billing_support | engineering | identity_access | product | security_ops | customer_success\n"
    "- summary: one concise sentence (<= 120 chars).\n"
    "Use ONLY the exact strings listed above for each field."
)


async def classify_ticket_llm(
    subject: str,
    description: str,
    *,
    db: AsyncSession | None = None,
    organization_id: UUID | None = None,
    user_id: UUID | None = None,
    commit: bool = False,
    provider: LLMProvider | None = None,
    max_tokens: int = 128,
) -> tuple[TicketClassification, LLMResponse]:
    llm = provider or get_llm_provider()
    prompt = f"Subject: {subject.strip()}\nDescription: {description.strip()}"

    classification, llm_response = await llm.generate_json(
        prompt=prompt,
        schema=TicketClassification,
        system_prompt=CLASSIFICATION_SYSTEM_PROMPT,
        temperature=0.0,
        max_tokens=max_tokens,
    )

    if db is not None and organization_id is not None:
        await log_llm_usage(
            db,
            organization_id=organization_id,
            user_id=user_id,
            feature="classification",
            llm_response=llm_response,
            commit=commit,
        )

    return classification, llm_response
