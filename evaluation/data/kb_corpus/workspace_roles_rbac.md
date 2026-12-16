# Workspace Roles, Permissions, and Multi-Tenant Isolation

## Role-Based Access Control (RBAC) Matrix

Every SupportPilot user belongs to a single organization and holds one of three RBAC roles: `admin`, `agent`, or `customer`.

- **Admin (`admin`)**: Full administrative control within their organization. Admins can create and deactivate users (`POST /api/v1/auth/users`), upload and delete Knowledge Base documents, run RAG queries, view/update/classify/escalate all organization tickets, use the AI agent, approve or reject Human-in-the-Loop (HITL) agent requests, and access the **Admin Dashboard** (`/admin`).
- **Agent (`agent`)**: Support staff role. Agents can run RAG queries, view Knowledge Base document metadata (`GET /api/v1/documents`), view, update, classify, and escalate all tickets in their organization, use the AI agent, and approve or reject HITL requests (`/approvals`). Agents are **denied (`403 Forbidden`)** from uploading or deleting Knowledge Base documents, creating users, or viewing the Admin Dashboard.
- **Customer (`customer`)**: End-user role. Customers can run RAG queries, use the AI agent, submit support tickets, and view **only their own** tickets and conversations. Customers are **denied (`403 Forbidden`)** from viewing other users' tickets or conversations, uploading/deleting KB documents, deciding HITL approvals, or accessing the Admin Dashboard.

## Self-Registration vs. Admin Provisioning

Public self-registration (`POST /api/v1/auth/register`) requires a valid `organization_slug` and only permits the `customer` role; attempting to self-register with `admin` or `agent` is rejected with `403 Forbidden`. New organizations are created via `POST /api/v1/auth/register-org`, which provisions the initial `admin` user. Admins can deactivate any user (`is_active = false`), immediately blocking login and active JWT requests with `403 Forbidden`.

## Strict Multi-Tenant Isolation

Every database table (except `organizations`) is strictly scoped by `organization_id` derived from the verified JWT (`org_id` claim). Client-supplied `organization_id` headers or body parameters cannot override JWT claims—if a mismatched `organization_id` is supplied, the API rejects the request with `403 Forbidden`. Cross-tenant lookups by resource UUID (documents, tickets, conversations, approvals) return `404 Not Found` so attackers cannot infer whether an ID exists in another tenant.

## Human-in-the-Loop (HITL) Agent Guardrails

The LangGraph AI assistant is restricted to an explicit 5-tool allow-list: `search_docs`, `check_ticket`, `recommend_department`, `create_ticket`, and `escalate`. Any disallowed action (such as `run_sql`, `delete_database`, `refund_payment`, or `delete_user`) is deterministically blocked by the guard node. Sensitive actions (`create_ticket` and `escalate`) pause execution via PostgreSQL checkpoints until an `admin` or `agent` approves or rejects the request.
