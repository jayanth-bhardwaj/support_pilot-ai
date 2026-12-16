# API Authentication, Rate Limits, and Webhooks

## API Authentication and Scoped Tokens

SupportPilot REST APIs (`/api/v1/*`) authenticate requests using either short-lived user JWTs (`ACCESS_TOKEN_EXPIRE_MINUTES=60`) or organization-scoped API keys passed in the `Authorization: Bearer <token>` header. API keys can be scoped to read-only (`rag:read`, `tickets:read`) or read-write (`tickets:write`, `documents:write`) permissions from **Workspace Settings > Developers > API Keys**.

## Rate Limits by Plan

API rate limits are enforced per organization using a sliding 60-second window in Redis:
- **Starter Plan**: **120 requests per minute** across all endpoints, burst up to 20 requests per second.
- **Pro Plan**: **600 requests per minute** across all endpoints, burst up to 60 requests per second.
- **Enterprise Plan**: **3,000 requests per minute** default (expandable up to 10,000 requests per minute on dedicated clusters).
- **Document Upload Endpoint (`/api/v1/documents/upload`)**: capped at **20 uploads per minute** per organization regardless of tier to protect worker ingestion queues.

Every API response includes standard rate-limit headers: `X-RateLimit-Limit`, `X-RateLimit-Remaining`, and `X-RateLimit-Reset` (UTC epoch seconds). Exceeding the limit returns HTTP `429 Too Many Requests` with a `Retry-After` header indicating how many seconds to wait before retrying.

## Webhook Events and Payload Delivery

Webhooks notify external systems in real time when key workspace events occur. Supported event types include:
- `ticket.created`, `ticket.updated`, `ticket.escalated`, `ticket.resolved`
- `document.completed`, `document.failed`
- `approval.requested`, `approval.decided`

Webhook endpoints must respond with an HTTP `2xx` status code within **10 seconds**. Connections exceeding 10 seconds are aborted and treated as delivery failures.

## Webhook Signature Verification (HMAC-SHA256)

Every webhook request includes an `X-SupportPilot-Signature` header formatted as `t=<unix_timestamp>,v1=<hex_hmac>` and a unique `X-SupportPilot-Delivery-Id` header for idempotency.

To verify authenticity:
1. Concatenate the timestamp `t`, a literal period `.`, and the raw UTF-8 request body: `signed_payload = f"{t}.{raw_body}"`.
2. Compute the HMAC-SHA256 hex digest using your webhook signing secret (`whsec_...`).
3. Compare using constant-time equality (`hmac.compare_digest`) and reject timestamps older than **5 minutes (300 seconds)** to prevent replay attacks.

## Webhook Retry Policy

Failed webhook deliveries (network timeouts or non-`2xx` HTTP responses) are retried automatically with exponential backoff plus jitter up to **8 attempts over 24 hours** (intervals roughly 1m, 5m, 15m, 30m, 1h, 3h, 6h, and 12h). If an endpoint fails consecutively for **72 hours**, it is automatically disabled and an alert email is sent to workspace admins.
