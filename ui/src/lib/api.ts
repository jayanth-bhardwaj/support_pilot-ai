import type {
  AdminDashboardMetrics,
  AgentChatResponse,
  ApprovalDecisionResponse,
  ApprovalOut,
  AuthTokenResponse,
  ClassifierMethod,
  ConversationDetailOut,
  ConversationOut,
  DocumentOut,
  RagQueryResponse,
  Role,
  TicketClassification,
  TicketOut,
  TicketStatus,
  UserOut,
} from "../types/api";

const RAW_BASE = import.meta.env.VITE_API_BASE_URL || "/api";
export const API_BASE_URL = RAW_BASE.replace(/\/+$/, "");

const TOKEN_STORAGE_KEY = "supportpilot_token";

export class ApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

export function getStoredToken(): string | null {
  return localStorage.getItem(TOKEN_STORAGE_KEY);
}

export function setStoredToken(token: string | null): void {
  if (token) {
    localStorage.setItem(TOKEN_STORAGE_KEY, token);
  } else {
    localStorage.removeItem(TOKEN_STORAGE_KEY);
  }
}

async function parseErrorDetail(res: Response): Promise<string> {
  try {
    const data = await res.json();
    if (typeof data?.detail === "string") {
      return data.detail;
    }
    if (Array.isArray(data?.detail)) {
      return data.detail
        .map((item: { msg?: string; loc?: unknown[] }) => item.msg || JSON.stringify(item))
        .join("; ");
    }
    return JSON.stringify(data);
  } catch {
    return res.statusText || `HTTP ${res.status}`;
  }
}

async function request<T>(
  path: string,
  options: RequestInit = {},
  requiresAuth = true
): Promise<T> {
  const headers = new Headers(options.headers || {});
  const isFormData =
    typeof FormData !== "undefined" && options.body instanceof FormData;

  if (!isFormData && options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  if (requiresAuth) {
    const token = getStoredToken();
    if (token) {
      headers.set("Authorization", `Bearer ${token}`);
    }
  }

  const response = await fetch(`${API_BASE_URL}/v1${path}`, {
    ...options,
    headers,
  });

  if (!response.ok) {
    const detail = await parseErrorDetail(response);
    throw new ApiError(response.status, detail);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

export const api = {
  // Auth
  registerOrg(payload: {
    organization_name: string;
    organization_slug: string;
    admin_email: string;
    admin_password: string;
    admin_full_name: string;
  }): Promise<AuthTokenResponse> {
    return request<AuthTokenResponse>(
      "/auth/register-org",
      { method: "POST", body: JSON.stringify(payload) },
      false
    );
  },

  registerCustomer(payload: {
    organization_slug: string;
    email: string;
    password: string;
    full_name: string;
  }): Promise<AuthTokenResponse> {
    return request<AuthTokenResponse>(
      "/auth/register",
      { method: "POST", body: JSON.stringify({ ...payload, role: "customer" }) },
      false
    );
  },

  login(payload: {
    email: string;
    password: string;
    organization_slug?: string;
  }): Promise<AuthTokenResponse> {
    return request<AuthTokenResponse>(
      "/auth/login",
      {
        method: "POST",
        body: JSON.stringify({
          email: payload.email,
          password: payload.password,
          organization_slug: payload.organization_slug || null,
        }),
      },
      false
    );
  },

  getMe(): Promise<UserOut> {
    return request<UserOut>("/auth/me");
  },

  createUser(payload: {
    email: string;
    password: string;
    full_name: string;
    role: Role;
  }): Promise<UserOut> {
    return request<UserOut>("/auth/users", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  // Knowledge Base Documents & RAG
  uploadDocument(file: File): Promise<DocumentOut> {
    const formData = new FormData();
    formData.append("file", file);
    return request<DocumentOut>("/documents/upload", {
      method: "POST",
      body: formData,
    });
  },

  listDocuments(): Promise<DocumentOut[]> {
    return request<DocumentOut[]>("/documents");
  },

  deleteDocument(documentId: string): Promise<void> {
    return request<void>(`/documents/${documentId}`, {
      method: "DELETE",
    });
  },

  queryRag(payload: { query: string; top_k?: number }): Promise<RagQueryResponse> {
    return request<RagQueryResponse>("/rag/query", {
      method: "POST",
      body: JSON.stringify({
        query: payload.query,
        top_k: payload.top_k ?? 5,
      }),
    });
  },

  // Tickets & Classification
  createTicket(payload: {
    subject: string;
    description: string;
    classifier: ClassifierMethod;
  }): Promise<TicketOut> {
    return request<TicketOut>("/tickets", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  classifyTicket(payload: {
    subject: string;
    description: string;
    method: ClassifierMethod;
  }): Promise<TicketClassification> {
    return request<TicketClassification>("/tickets/classify", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  listTickets(): Promise<TicketOut[]> {
    return request<TicketOut[]>("/tickets");
  },

  updateTicket(
    ticketId: string,
    payload: { status?: TicketStatus; assigned_department?: string | null }
  ): Promise<TicketOut> {
    return request<TicketOut>(`/tickets/${ticketId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
  },

  // Agent & HITL Approvals
  chatAgent(payload: {
    message: string;
    conversation_id?: string | null;
  }): Promise<AgentChatResponse> {
    return request<AgentChatResponse>("/agent/chat", {
      method: "POST",
      body: JSON.stringify({
        message: payload.message,
        conversation_id: payload.conversation_id ?? null,
      }),
    });
  },

  listConversations(): Promise<ConversationOut[]> {
    return request<ConversationOut[]>("/agent/conversations");
  },

  getConversation(conversationId: string): Promise<ConversationDetailOut> {
    return request<ConversationDetailOut>(`/agent/conversations/${conversationId}`);
  },

  listApprovals(): Promise<ApprovalOut[]> {
    return request<ApprovalOut[]>("/approvals");
  },

  decideApproval(
    approvalId: string,
    payload: { decision: "approved" | "rejected"; note?: string }
  ): Promise<ApprovalDecisionResponse> {
    return request<ApprovalDecisionResponse>(`/approvals/${approvalId}/decision`, {
      method: "POST",
      body: JSON.stringify({
        decision: payload.decision,
        note: payload.note?.trim() ? payload.note.trim() : null,
      }),
    });
  },

  // Admin Dashboard
  getAdminDashboard(): Promise<AdminDashboardMetrics> {
    return request<AdminDashboardMetrics>("/admin/dashboard");
  },
};
