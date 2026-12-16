import argparse
import json
import random
from pathlib import Path
from typing import Any

from backend.app.services.classification.schema import (
    CATEGORIES,
    DEPARTMENTS,
    INTENTS,
    PRIORITIES,
    SENTIMENTS,
    TicketClassification,
)

DEFAULT_TICKETS_OUTPUT = Path("evaluation/data/tickets_dataset.jsonl")

# Scenario blueprints grouped by (category, intent, department).
# Each tuple provides realistic subject/description templates across varied contexts.
_SCENARIOS: list[dict[str, Any]] = [
    # 1. billing -> billing_support (refund_request, plan_upgrade, how_to_question)
    {
        "category": "billing",
        "intent": "refund_request",
        "department": "billing_support",
        "subjects": [
            "Duplicate invoice charge on {plan} subscription",
            "Requesting refund for accidental {plan} renewal",
            "Overbilled twice on invoice #{inv} this month",
            "Refund needed after canceling {plan} seats",
            "Double payment posted to corporate card for {org}",
            "Unexpected renewal charge after trial cancellation",
        ],
        "bodies": [
            "We noticed invoice #{inv} charged ${amount} twice to our {card} card for the {plan} plan.",
            "Our {plan} subscription auto-renewed for ${amount} right after we submitted cancellation.",
            "We removed {seats} unused seats last cycle, yet we were billed ${amount} again on invoice #{inv}.",
            "Accounting flagged a duplicate ${amount} charge on {org}'s billing statement for {plan}.",
            "Please reverse the extra ${amount} charge on invoice #{inv} and send an updated credit memo.",
            "Our trial ended early and billed ${amount} for {plan}; we need a full refund to {card}.",
        ],
    },
    {
        "category": "billing",
        "intent": "plan_upgrade",
        "department": "billing_support",
        "subjects": [
            "Upgrade {org} from Starter to {plan} tier",
            "Adding {seats} additional agent licenses to {plan}",
            "Switch {org} billing cycle to annual Enterprise plan",
            "Quote request to expand our {plan} workspace seats",
            "Need to upgrade storage quota and {plan} seats",
            "Move {org} from monthly to annual {plan} contract",
        ],
        "bodies": [
            "We want to upgrade {org} to the {plan} tier and add {seats} more team seats this week.",
            "Our team is growing fast and needs {seats} additional licenses plus annual {plan} invoicing.",
            "Can you activate the {plan} plan with {seats} seats and send a pro-rated invoice for ${amount}?",
            "Please help us transition {org} onto {plan} with annual billing via PO and wire transfer.",
            "We outgrew our current limits and would like to upgrade to {plan} for {seats} active agents.",
            "Could billing enable {plan} features immediately and bill {org} on our next cycle?",
        ],
    },
    {
        "category": "billing",
        "intent": "how_to_question",
        "department": "billing_support",
        "subjects": [
            "Where to download VAT tax receipts for {org}",
            "How to update company billing email and {card}",
            "Question about PO number field on {plan} invoices",
            "How to split billing across two cost centers",
            "Locating past PDF invoices for {org} audit",
            "Changing payment method from {card} to ACH",
        ],
        "bodies": [
            "Our finance team needs to know where to download historical PDF tax receipts for {org}.",
            "Could you explain how to add our VAT ID and update the {card} card on file?",
            "Where in the billing portal can we enter a purchase order number for {plan} renewals?",
            "Please share instructions for switching our payment method from {card} to ACH transfer.",
            "We are preparing quarterly books and need steps to export all {org} invoices.",
            "Can a non-admin finance contact receive monthly invoice copies without full admin access?",
        ],
    },
    # 2. technical_bug -> engineering (bug_report, incident_escalation)
    {
        "category": "technical_bug",
        "intent": "bug_report",
        "department": "engineering",
        "subjects": [
            "REST API returns HTTP {code} on {feature} endpoint",
            "Webhook deliveries failing with timeout in {feature}",
            "CSV import crashes on UTF-8 characters in {feature}",
            "{feature} dashboard filters reset after page refresh",
            "Search pagination skips records in {feature} view",
            "Background sync stuck at 0% for {feature} connector",
        ],
        "bodies": [
            "Whenever our integration calls {feature}, the API throws HTTP {code} and drops payloads.",
            "The {feature} webhook endpoint times out after 10 seconds even for small JSON events.",
            "Uploading a valid CSV into {feature} fails with a server {code} parsing exception.",
            "After filtering tickets in {feature}, refreshing the browser clears all selected columns.",
            "Pagination in {feature} repeats page 2 items and misses records created after midnight UTC.",
            "Our scheduled {feature} sync job has been stalled for 45 minutes with error code {code}.",
        ],
    },
    {
        "category": "technical_bug",
        "intent": "incident_escalation",
        "department": "engineering",
        "subjects": [
            "Production outage: {feature} completely down for {org}",
            "Critical latency spike and {code} errors across {feature}",
            "Urgent: real-time {feature} pipeline halted in production",
            "All customer webhooks failing with HTTP {code} since 08:00 UTC",
            "Major regression breaking {feature} for all {seats} agents",
            "Database timeout crashing {feature} checkout flow",
        ],
        "bodies": [
            "Production {feature} is completely unavailable for all {seats} agents at {org} with HTTP {code}.",
            "Every customer request hitting {feature} has failed since 08:00 UTC and requires urgent escalation.",
            "Our live production workflow is down because {feature} returns {code} on every API call.",
            "This outage is blocking all customer operations at {org}; please page on-call engineering immediately.",
            "Latency on {feature} jumped above 30 seconds before dropping connections with {code} errors.",
            "Zero messages are processing in {feature} right now—we need immediate incident escalation.",
        ],
    },
    # 3. account_access -> identity_access (password_reset, how_to_question, incident_escalation)
    {
        "category": "account_access",
        "intent": "password_reset",
        "department": "identity_access",
        "subjects": [
            "Password reset email not arriving for {user_email}",
            "Locked out after {attempts} failed MFA login attempts",
            "Cannot reset password on {org} workspace account",
            "Recovery link expired immediately for {user_email}",
            "Need MFA reset after replacing mobile phone",
            "Account locked following password rotation for {user_email}",
        ],
        "bodies": [
            "User {user_email} requested a password reset link three times but no email arrived.",
            "My account is locked after {attempts} MFA attempts and I cannot sign in to {org}.",
            "Clicking the password reset URL gives an invalid token error for {user_email}.",
            "I got a new phone and lost my authenticator codes; please reset MFA and password access.",
            "After our company password rotation, {user_email} is stuck in a reset loop.",
            "Please unlock {user_email} and trigger a fresh password recovery email.",
        ],
    },
    {
        "category": "account_access",
        "intent": "how_to_question",
        "department": "identity_access",
        "subjects": [
            "How to configure Okta SAML SSO for {org}",
            "Setting up SCIM user provisioning with Azure AD",
            "How to enforce 2FA for all {org} agents",
            "Steps to rotate SSO X.509 signing certificate",
            "Configuring role-based permissions for external contractors",
            "How to whitelist corporate IP ranges for login",
        ],
        "bodies": [
            "Could you share the ACS URL and Entity ID needed to configure Okta SAML SSO for {org}?",
            "We want to automate user onboarding via SCIM from Azure AD—where do we generate a bearer token?",
            "How can an admin mandate two-factor authentication across all {seats} workspace members?",
            "Our IdP certificate expires next week; what are the exact steps to rotate it without downtime?",
            "Where do we configure custom RBAC restrictions so contractors only see assigned queues?",
            "Please point us to the guide for setting login IP allow-lists on our {plan} tenant.",
        ],
    },
    {
        "category": "account_access",
        "intent": "incident_escalation",
        "department": "identity_access",
        "subjects": [
            "SSO outage blocking all {seats} users at {org}",
            "Okta SAML login rejecting every employee with 403",
            "Urgent: identity provider sync deactivated admin accounts",
            "All agents locked out of {org} workspace after SSO update",
        ],
        "bodies": [
            "Every employee at {org} is locked out because SAML SSO rejects valid assertions with 403.",
            "Our SCIM sync accidentally suspended {seats} active agent accounts including admins.",
            "Nobody at {org} can log into SupportPilot right now—please escalate to identity engineering.",
            "Login authentication has been failing across the entire {org} organization for 40 minutes.",
        ],
    },
    # 4. feature_request -> product (plan_upgrade, how_to_question)
    {
        "category": "feature_request",
        "intent": "plan_upgrade",
        "department": "product",
        "subjects": [
            "Requesting custom SLA timer fields in {plan} roadmap",
            "Feature request: multi-language auto-translation for {feature}",
            "Need custom webhook retry policies for {org}",
            "Can {plan} support bi-directional Jira sync soon?",
            "Feature idea: Slack thread mirroring in {feature}",
            "Requesting scheduled PDF executive reports for {org}",
        ],
        "bodies": [
            "We would love custom SLA pause states in {feature} as we evaluate upgrading to {plan}.",
            "Adding automatic Spanish and German translation in {feature} would help {org} expand globally.",
            "Could the product team consider configurable exponential backoff for {feature} webhooks?",
            "Bi-directional Jira issue linking is high on our wishlist before we move to {plan}.",
            "Having native Slack thread synchronization inside {feature} would save our {seats} agents hours.",
            "Please add weekly scheduled executive summary PDFs to the {plan} feature roadmap.",
        ],
    },
    {
        "category": "feature_request",
        "intent": "how_to_question",
        "department": "product",
        "subjects": [
            "Is there an existing workaround for bulk tag editing?",
            "Does {feature} support custom JSON metadata fields today?",
            "Checking roadmap status for Dark Mode and keyboard shortcuts",
            "Can we customize ticket status workflows in {feature}?",
            "Looking for API support to batch-update {feature} labels",
            "Does {org} tenant support custom branding on portal emails?",
        ],
        "bodies": [
            "Before submitting a formal enhancement request, is bulk tag editing already possible in {feature}?",
            "Can we attach arbitrary JSON attributes to tickets via the {feature} API today?",
            "Where can we vote on or track the product roadmap for keyboard shortcuts and dark theme?",
            "Is there a way to add custom intermediate workflow states inside {feature}?",
            "Does the current REST API expose batch label endpoints, or is that planned for Q3?",
            "Could you confirm whether custom email sender domains are available or on the roadmap?",
        ],
    },
    # 5. security_privacy -> security_ops (data_export, incident_escalation, how_to_question)
    {
        "category": "security_privacy",
        "intent": "data_export",
        "department": "security_ops",
        "subjects": [
            "GDPR Article 15 full data export request for {org}",
            "Need encrypted audit log archive for compliance review",
            "Requesting user PII export and deletion confirmation",
            "CCPA customer data portability export for {user_email}",
            "Exporting 12 months of security access logs for {org}",
            "Need JSON archive of all {org} records before offboarding",
        ],
        "bodies": [
            "Under GDPR Article 15, please generate a complete encrypted data export for {user_email}.",
            "Our external auditors require a signed export of all {org} security access logs.",
            "Please provide a full PII export for {user_email} and confirm retention deletion timelines.",
            "We received a CCPA portability request for {user_email} and need the downloadable JSON bundle.",
            "Can security ops prepare an archive of login IP logs and permission changes for {org}?",
            "We need a verifiable export of all tenant records and audit trails for {org} compliance.",
        ],
    },
    {
        "category": "security_privacy",
        "intent": "incident_escalation",
        "department": "security_ops",
        "subjects": [
            "Suspected unauthorized API token usage on {org}",
            "Urgent: anomalous login alerts from unknown country",
            "Possible credential exposure—revoke all {org} sessions now",
            "Security alert: unexpected admin role escalation detected",
            "Urgent request to investigate suspicious {feature} data download",
            "Report of phishing email spoofing {org} support domain",
        ],
        "bodies": [
            "We detected unfamiliar IP addresses using an API token on {org}; please revoke and investigate.",
            "Multiple impossible-travel login alerts triggered for {user_email}—treat as a security incident.",
            "A developer accidentally pushed a token; we need immediate session revocation and log review.",
            "Audit logs show an unrecognized admin role change at 03:15 UTC; escalate to security ops.",
            "Someone exported bulk records from {feature} without authorization—please lock the account.",
            "Customers reported phishing emails mimicking {org} support; please escalate to security ops.",
        ],
    },
    {
        "category": "security_privacy",
        "intent": "how_to_question",
        "department": "security_ops",
        "subjects": [
            "Requesting latest SOC 2 Type II report and DPA",
            "Questions about encryption at rest and key rotation",
            "How long are deleted attachments retained in backups?",
            "Security questionnaire on data residency in EU regions",
        ],
        "bodies": [
            "Our InfoSec team needs your latest SOC 2 Type II attestation and signed DPA for {org}.",
            "Could security ops confirm AES-256 encryption standards and KMS key rotation frequency?",
            "After a customer deletes a document, how many days until backup snapshots purge the bytes?",
            "Does {org} have the option to pin all vector and ticket data inside EU data centers?",
        ],
    },
    # 6. onboarding_usage -> customer_success (how_to_question, data_export, plan_upgrade)
    {
        "category": "onboarding_usage",
        "intent": "how_to_question",
        "department": "customer_success",
        "subjects": [
            "Getting started: best practices for structuring {feature}",
            "How to onboard {seats} new support agents efficiently",
            "Training session request for {org} knowledge base setup",
            "How to organize FAQ markdown files for better RAG recall",
            "Walkthrough needed for setting up escalation rules",
            "Quick question on configuring agent macros and templates",
        ],
        "bodies": [
            "We just launched {org} and want guidance on structuring {feature} for our {seats} agents.",
            "What is the recommended onboarding checklist to train {seats} new hires this month?",
            "Could customer success schedule a 30-minute kickoff call to review our knowledge base layout?",
            "How should we format FAQ markdown documents so retrieval accuracy stays high?",
            "Can you walk us through creating clean department routing and escalation workflows?",
            "Where do new agents find canned response templates during their first week?",
        ],
    },
    {
        "category": "onboarding_usage",
        "intent": "data_export",
        "department": "customer_success",
        "subjects": [
            "How to export onboarding completion metrics to CSV",
            "Downloading weekly ticket volume report for {org} review",
            "Need historical Q&A log export for executive QBR",
            "Exporting knowledge base document inventory list",
        ],
        "bodies": [
            "For our quarterly business review, how do we export {org} onboarding metrics to CSV?",
            "Customer success asked us to bring weekly ticket stats—where can we download that report?",
            "Can we export our Q&A conversation summaries to share adoption progress with leadership?",
            "How do we download a spreadsheet listing all uploaded KB documents and chunk counts?",
        ],
    },
]

_TONE_WRAPPERS: dict[str, list[tuple[str, str]]] = {
    "positive": [
        ("Thank you for the awesome platform! ", "Appreciate your help as always."),
        ("We really love using SupportPilot at {org}. ", "Thanks a bunch!"),
        ("Great experience with your team so far! ", "Looking forward to your reply."),
    ],
    "neutral": [
        ("Hello support team, ", "Thank you."),
        ("Hi there, ", "Please let us know when you have an update."),
        ("Good morning, ", "Regards, {org} Operations."),
    ],
    "negative": [
        ("We are quite disappointed about this issue. ", "This has been inconvenient for our team."),
        ("Unfortunately, this problem keeps slowing us down. ", "Not happy with the current behavior."),
        ("This is a frustrating setback for {org}. ", "We expected smoother reliability."),
    ],
    "frustrated": [
        ("This is completely unacceptable! ", "We are extremely frustrated and need action immediately!"),
        ("Seriously, this is still broken after multiple tries! ", "This is ridiculous and blocking everything!"),
        ("We are fed up with waiting on this critical issue! ", "Fix this urgently—our team is stuck!"),
    ],
}

_PRIORITY_MATRIX: dict[tuple[str, str], list[str]] = {
    ("incident_escalation", "frustrated"): ["urgent", "urgent", "high"],
    ("incident_escalation", "negative"): ["urgent", "high", "urgent"],
    ("incident_escalation", "neutral"): ["high", "urgent"],
    ("bug_report", "frustrated"): ["high", "urgent", "high"],
    ("bug_report", "negative"): ["high", "medium", "high"],
    ("bug_report", "neutral"): ["medium", "high"],
    ("bug_report", "positive"): ["medium", "low"],
    ("password_reset", "frustrated"): ["high", "urgent"],
    ("password_reset", "negative"): ["high", "medium"],
    ("password_reset", "neutral"): ["medium", "high"],
    ("refund_request", "frustrated"): ["high", "urgent"],
    ("refund_request", "negative"): ["medium", "high"],
    ("refund_request", "neutral"): ["medium", "low"],
    ("data_export", "frustrated"): ["high", "medium"],
    ("data_export", "negative"): ["medium", "high"],
    ("data_export", "neutral"): ["medium", "low"],
    ("plan_upgrade", "positive"): ["low", "medium"],
    ("plan_upgrade", "neutral"): ["medium", "low"],
    ("how_to_question", "positive"): ["low", "low", "medium"],
    ("how_to_question", "neutral"): ["low", "medium", "low"],
    ("how_to_question", "negative"): ["medium", "low"],
}

_ORGS = ["Acme Cloud", "Northstar Health", "FinPulse", "Beacon Retail", "Orbit Labs", "Vanguard Logistics"]
_PLANS = ["Pro", "Growth", "Enterprise", "Scale"]
_CARDS = ["Visa-4242", "Mastercard-8811", "Amex-1009"]
_FEATURES = ["RAG Search", "Ticket Router", "Webhook Engine", "Analytics Export", "Bulk Importer", "Agent Studio"]
_EMAILS = ["alex.rivera@acme.io", "priya.nair@finpulse.com", "jordan.lee@northstar.org", "maya.chen@orbitlabs.ai"]
_CODES = [500, 502, 503, 504, 429]


def _make_summary(subject: str, body: str) -> str:
    first_sentence = body.strip().split(".")[0].strip()
    summary = f"{subject.strip()}: {first_sentence}"
    if len(summary) > 300:
        summary = summary[:297].rstrip() + "..."
    return summary


def generate_tickets_dataset(num_tickets: int = 180, seed: int = 42) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    rows: list[dict[str, Any]] = []

    # Round-robin across scenarios grouped by category so all 6 categories are evenly balanced
    by_category: dict[str, list[dict[str, Any]]] = {cat: [] for cat in CATEGORIES}
    for scenario in _SCENARIOS:
        by_category[scenario["category"]].append(scenario)

    per_category = num_tickets // len(CATEGORIES)
    remainder = num_tickets % len(CATEGORIES)

    sentiment_cycle_by_intent: dict[str, list[str]] = {
        "incident_escalation": ["frustrated", "negative", "neutral"],
        "bug_report": ["frustrated", "negative", "neutral", "positive"],
        "password_reset": ["frustrated", "negative", "neutral"],
        "refund_request": ["frustrated", "negative", "neutral"],
        "data_export": ["neutral", "negative", "frustrated"],
        "plan_upgrade": ["positive", "neutral"],
        "how_to_question": ["positive", "neutral", "negative"],
    }

    idx = 0
    for cat_idx, category in enumerate(CATEGORIES):
        count = per_category + (1 if cat_idx < remainder else 0)
        cat_scenarios = by_category[category]
        for j in range(count):
            idx += 1
            scenario = cat_scenarios[j % len(cat_scenarios)]
            intent = scenario["intent"]
            sentiments = sentiment_cycle_by_intent[intent]
            sentiment = sentiments[(j + cat_idx) % len(sentiments)]
            priorities = _PRIORITY_MATRIX[(intent, sentiment)]
            priority = priorities[(j + idx) % len(priorities)]

            ctx = {
                "org": _ORGS[(idx + j) % len(_ORGS)],
                "plan": _PLANS[(idx * 3 + j) % len(_PLANS)],
                "card": _CARDS[(idx + j * 2) % len(_CARDS)],
                "feature": _FEATURES[(idx + j) % len(_FEATURES)],
                "user_email": _EMAILS[(idx + j) % len(_EMAILS)],
                "code": _CODES[(idx + j) % len(_CODES)],
                "inv": 4000 + idx * 17,
                "amount": rng.choice([99, 149, 299, 499, 850, 1200]),
                "seats": rng.choice([5, 12, 25, 40, 75]),
                "attempts": rng.choice([3, 5, 7]),
            }

            subj_tmpl = scenario["subjects"][(j + idx) % len(scenario["subjects"])]
            body_tmpl = scenario["bodies"][(j * 2 + idx) % len(scenario["bodies"])]
            subject = subj_tmpl.format(**ctx)
            core_body = body_tmpl.format(**ctx)

            prefix_tmpl, suffix_tmpl = _TONE_WRAPPERS[sentiment][(idx + j) % len(_TONE_WRAPPERS[sentiment])]
            prefix = prefix_tmpl.format(**ctx)
            suffix = suffix_tmpl.format(**ctx)
            description = f"{prefix}{core_body} {suffix}".strip()
            summary = _make_summary(subject, core_body)

            validated = TicketClassification(
                category=category,
                priority=priority,
                sentiment=sentiment,
                intent=intent,
                department=scenario["department"],
                summary=summary,
            )

            rows.append(
                {
                    "id": f"TKT-{idx:04d}",
                    "subject": subject,
                    "description": description,
                    **validated.model_dump(),
                }
            )

    rng.shuffle(rows)
    return rows


def write_tickets_dataset(output_path: Path, num_tickets: int = 180, seed: int = 42) -> list[dict[str, Any]]:
    rows = generate_tickets_dataset(num_tickets=num_tickets, seed=seed)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate synthetic labeled ticket dataset.")
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_TICKETS_OUTPUT,
        help="Output JSONL path",
    )
    parser.add_argument("--num-tickets", type=int, default=180, help="Number of tickets to generate (>=180)")
    parser.add_argument("--seed", type=int, default=42, help="Random seed")
    args = parser.parse_args()

    if args.num_tickets < 180:
        raise ValueError("num_tickets must be >= 180")

    rows = write_tickets_dataset(args.output, num_tickets=args.num_tickets, seed=args.seed)

    # Verify taxonomy coverage
    for field, expected in (
        ("category", set(CATEGORIES)),
        ("priority", set(PRIORITIES)),
        ("sentiment", set(SENTIMENTS)),
        ("intent", set(INTENTS)),
        ("department", set(DEPARTMENTS)),
    ):
        present = {r[field] for r in rows}
        missing = expected - present
        if missing:
            raise RuntimeError(f"Generated dataset missing {field} labels: {sorted(missing)}")

    print(f"Generated {len(rows)} labeled tickets -> {args.output}")


if __name__ == "__main__":
    main()
