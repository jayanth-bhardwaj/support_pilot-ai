# Data Privacy, Security, and GDPR Compliance

## Encryption and Infrastructure Security

SupportPilot encrypts all customer data both in transit and at rest:
- **In Transit**: All external API, UI, and webhook traffic requires **TLS 1.2 or TLS 1.3** with HSTS enabled.
- **At Rest**: PostgreSQL databases, pgvector embeddings, Redis persistence volumes, and uploaded document files are encrypted using **AES-256** keys managed via cloud KMS with automatic 90-day key rotation.

SupportPilot is SOC 2 Type II certified and undergoes annual third-party penetration testing. Penetration test executive summaries and SOC 2 reports are available under NDA from **Workspace Settings > Compliance**.

## Data Residency Options

At organization creation (`POST /api/v1/auth/register-org` or Enterprise onboarding), customers select a primary storage region:
- **US-East (`us-east-1`)**: Default region for North American tenants.
- **EU-Frankfurt (`eu-central-1`)**: Dedicated EU residency guaranteeing that uploaded KB documents, pgvector chunks, tickets, and LangGraph checkpoints never leave the European Union.

When using the local open-weights `HFLocalProvider`, all LLM inference runs inside the customer's regional compute boundary with zero data sent to external third-party AI vendors. Customers opting into OpenAI or Gemini APIs have zero-data-retention (ZDR) enterprise agreements applied where supported.

## Data Retention Policies

By default, support tickets, RAG query logs, and conversation transcripts are retained for **7 years**, while security and admin audit logs are retained for **365 days**. Enterprise admins can configure custom retention windows between **90 days and 7 years** under **Workspace Settings > Privacy > Retention**. Deleted documents are purged immediately from PostgreSQL (`documents` and `document_chunks` via cascade delete) and removed from object storage within **24 hours**.

## GDPR Data Subject Requests (Exports and Erasure)

SupportPilot provides a signed **Data Processing Addendum (DPA)** incorporating EU Standard Contractual Clauses (SCCs). Workspace admins can fulfill GDPR Article 15 (Right of Access) and Article 17 (Right to Erasure) directly:
- **Self-Service Data Export**: Under **Workspace Settings > Privacy > Export User Data**, enter a user's email to generate a machine-readable **JSON and CSV** archive of their profile, tickets, and conversation messages within 15 minutes.
- **Right to Erasure (Deletion)**: Submitting a GDPR erasure request permanently anonymizes or deletes the user's PII across tickets, logs, and checkpoints within **30 calendar days** (typically completed within 72 hours) and issues a cryptographic deletion receipt.
