export type Role = "admin" | "agent" | "customer";

export interface OrganizationOut {
  id: string;
  name: string;
  slug: string;
  created_at: string;
}

export interface UserOut {
  id: string;
  organization_id: string;
  email: string;
  full_name: string;
  role: Role;
  is_active: boolean;
  created_at: string;
}

export interface AuthTokenResponse {
  access_token: string;
  token_type: "bearer";
  user: UserOut;
  organization: OrganizationOut;
}

export type DocumentFileType = "pdf" | "docx" | "xlsx" | "markdown" | "txt";
export type DocumentStatus = "pending" | "processing" | "completed" | "failed";

export interface DocumentOut {
  id: string;
  organization_id: string;
  uploaded_by: string | null;
  filename: string;
  file_type: DocumentFileType;
  content_hash: string;
  storage_path: string;
  status: DocumentStatus;
  error_message: string | null;
  chunk_count: number;
  created_at: string;
  updated_at: string;
}

export interface CitationOut {
  document_id: string;
  filename: string;
  chunk_id: string;
  chunk_index: number;
  excerpt: string;
  score: number;
}

export interface RagQueryResponse {
  query: string;
  answer: string;
  refused: boolean;
  citations: CitationOut[];
  latency_ms: number;
}

export type TicketStatus =
  | "open"
  | "in_progress"
  | "escalated"
  | "resolved"
  | "closed";

export type ClassifierMethod = "sklearn" | "llm";

export interface TicketClassification {
  category: string;
  priority: string;
  sentiment: string;
  intent: string;
  department: string;
  summary: string;
}

export interface TicketOut extends TicketClassification {
  id: string;
  organization_id: string;
  created_by_user_id: string | null;
  subject: string;
  description: string;
  status: TicketStatus;
  classifier_source: ClassifierMethod;
  assigned_department: string | null;
  created_at: string;
  updated_at: string;
}

export type ConversationStatus = "active" | "awaiting_approval" | "completed";
export type ApprovalStatus = "pending" | "approved" | "rejected";

export interface PendingApprovalSummary {
  id: string;
  action_name: "create_ticket" | "escalate" | string;
  action_payload: Record<string, unknown>;
  status: ApprovalStatus;
}

export interface AgentChatResponse {
  conversation_id: string;
  status: ConversationStatus;
  reply: string;
  tool_calls: string[];
  blocked_actions: string[];
  pending_approval: PendingApprovalSummary | null;
}

export interface ConversationMessageOut {
  id: string;
  organization_id?: string;
  conversation_id?: string;
  role: "user" | "assistant" | "tool" | "system";
  content: string;
  metadata_json?: Record<string, unknown>;
  created_at: string;
}

export interface ConversationOut {
  id: string;
  organization_id: string;
  user_id: string;
  title: string;
  status: ConversationStatus;
  created_at: string;
  updated_at: string;
}

export interface ConversationDetailOut extends ConversationOut {
  messages: ConversationMessageOut[];
  approvals: ApprovalOut[];
}

export interface ApprovalOut {
  id: string;
  organization_id: string;
  conversation_id: string;
  requested_by_user_id: string;
  reviewed_by_user_id: string | null;
  thread_id: string;
  action_name: "create_ticket" | "escalate" | string;
  action_payload: Record<string, unknown>;
  status: ApprovalStatus;
  reviewer_note: string | null;
  created_at: string;
  reviewed_at: string | null;
}

export interface ApprovalDecisionResponse {
  approval: ApprovalOut;
  conversation_status: ConversationStatus;
  assistant_reply: string;
  created_ticket_id: string | null;
}

export interface AdminDashboardMetrics {
  organization_id: string;
  total_conversations: number;
  tickets_generated: number;
  top_questions: Array<{ query: string; count: number }>;
  unresolved_queries: Array<{
    id: string;
    query: string;
    top_score: number | null;
    created_at: string;
  }>;
  unresolved_query_count: number;
  ai_answer_quality: {
    grounded_rate: number;
    refusal_rate: number;
    avg_top_score: number | null;
  };
  average_latency_ms: number;
  token_usage: {
    prompt_tokens: number;
    completion_tokens: number;
    total_tokens: number;
    estimated_cost_usd: number;
  };
}
