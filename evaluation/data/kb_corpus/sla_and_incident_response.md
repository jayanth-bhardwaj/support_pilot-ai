# Service Level Agreements (SLA) and Incident Response

## Uptime Guarantees

SupportPilot guarantees monthly platform availability measured across API endpoints and web UI gateways:
- **Starter Plan**: Best-effort availability (no contractual SLA credits).
- **Pro Plan**: **99.9% monthly uptime SLA** (up to 43 minutes of unscheduled downtime per month).
- **Enterprise Plan**: **99.95% monthly uptime SLA** standard, or **99.99% monthly uptime SLA** with a dedicated multi-region deployment add-on.

Scheduled maintenance does not count toward downtime when announced at least **72 hours** in advance via `status.supportpilot.ai` and conducted during Sunday 02:00–06:00 UTC.

## Support Severity Levels and Response Targets

Support tickets and escalations are triaged into four severity levels with guaranteed initial response targets for Pro and Enterprise customers:
- **SEV-1 (Critical Outage)**: Complete production unavailability, authentication outage, or suspected security breach. Initial response within **15 minutes** (24/7 on-call engineering for Enterprise; 1 hour for Pro).
- **SEV-2 (Major Degradation)**: Core workflows such as RAG search, ticket ingestion, or agent HITL approvals are severely degraded with no practical workaround. Initial response within **1 hour**.
- **SEV-3 (Minor Issue)**: Non-critical feature defect or partial workflow disruption where a documented workaround exists. Initial response within **4 business hours**.
- **SEV-4 (General Inquiry)**: Feature requests, configuration questions, or documentation clarifications. Initial response within **1 business day**.

## Incident Communication and Postmortems

During an active SEV-1 or SEV-2 incident, SupportPilot publishes updates on `status.supportpilot.ai` every **30 minutes** until resolution. For any SEV-1 incident affecting Enterprise tenants, a written Root Cause Analysis (RCA) postmortem is delivered within **5 business days** after resolution.

## SLA Service Credit Policy

If monthly uptime falls below the contractual guarantee, eligible Pro and Enterprise customers receive service credits applied to their next invoice:
- **99.0% to < 99.9% (or < 99.95% Enterprise)**: **10% credit** of the monthly subscription fee.
- **95.0% to < 99.0%**: **25% credit** of the monthly subscription fee.
- **Below 95.0%**: **50% credit** of the monthly subscription fee.

To claim an SLA credit, a workspace admin must submit a billing ticket referencing the incident ID within **30 calendar days** of the end of the affected month.
