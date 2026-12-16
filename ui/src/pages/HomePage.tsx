import React, { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  AlertTriangle,
  Ban,
  BookOpen,
  Bot,
  Clock,
  FileText,
  MessageSquarePlus,
  Search,
  Send,
  ShieldAlert,
  Sparkles,
  Wrench,
} from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { api, ApiError } from "../lib/api";
import type {
  AgentChatResponse,
  ConversationMessageOut,
  ConversationOut,
  PendingApprovalSummary,
  RagQueryResponse,
} from "../types/api";

interface LocalChatItem {
  id: string;
  role: "user" | "assistant" | "tool" | "system";
  content: string;
  toolCalls?: string[];
  blockedActions?: string[];
  pendingApproval?: PendingApprovalSummary | null;
  createdAt?: string;
}

export const HomePage: React.FC = () => {
  const { user } = useAuth();

  // RAG Q&A state
  const [ragQuery, setRagQuery] = useState("");
  const [ragTopK, setRagTopK] = useState(5);
  const [ragLoading, setRagLoading] = useState(false);
  const [ragError, setRagError] = useState<string | null>(null);
  const [ragResult, setRagResult] = useState<RagQueryResponse | null>(null);

  // Agent state
  const [conversations, setConversations] = useState<ConversationOut[]>([]);
  const [activeConversationId, setActiveConversationId] = useState<string | null>(null);
  const [conversationStatus, setConversationStatus] = useState<string>("active");
  const [pendingApproval, setPendingApproval] = useState<PendingApprovalSummary | null>(
    null
  );
  const [messages, setMessages] = useState<LocalChatItem[]>([]);
  const [agentInput, setAgentInput] = useState("");
  const [agentLoading, setAgentLoading] = useState(false);
  const [agentError, setAgentError] = useState<string | null>(null);

  const loadConversations = useCallback(async () => {
    try {
      const list = await api.listConversations();
      setConversations(list);
    } catch {
      // Conversations list may fail transiently before backend is ready; surface on interaction
    }
  }, []);

  useEffect(() => {
    loadConversations();
  }, [loadConversations]);

  const handleSelectConversation = async (convId: string) => {
    setAgentError(null);
    setActiveConversationId(convId);
    try {
      const detail = await api.getConversation(convId);
      setConversationStatus(detail.status);
      setPendingApproval(
        detail.approvals?.find((a) => a.status === "pending") ?? null
      );
      setMessages(
        (detail.messages || []).map((m: ConversationMessageOut) => {
          const meta = m.metadata_json || {};
          return {
            id: m.id,
            role: m.role,
            content: m.content,
            toolCalls: Array.isArray(meta.tool_calls)
              ? (meta.tool_calls as string[])
              : undefined,
            blockedActions: Array.isArray(meta.blocked_actions)
              ? (meta.blocked_actions as string[])
              : undefined,
            createdAt: m.created_at,
          };
        })
      );
    } catch (err) {
      setAgentError(
        err instanceof ApiError ? err.detail : "Unable to load conversation details."
      );
    }
  };

  const handleNewConversation = () => {
    setActiveConversationId(null);
    setConversationStatus("active");
    setPendingApproval(null);
    setMessages([]);
    setAgentError(null);
  };

  const handleRagSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!ragQuery.trim()) return;
    setRagError(null);
    setRagLoading(true);
    try {
      const res = await api.queryRag({ query: ragQuery.trim(), top_k: ragTopK });
      setRagResult(res);
    } catch (err) {
      setRagError(err instanceof ApiError ? err.detail : "RAG query failed.");
    } finally {
      setRagLoading(false);
    }
  };

  const handleAgentSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const text = agentInput.trim();
    if (!text) return;
    setAgentError(null);
    setAgentLoading(true);

    const optimisticId = `local-${Date.now()}`;
    setMessages((prev) => [
      ...prev,
      { id: optimisticId, role: "user", content: text },
    ]);
    setAgentInput("");

    try {
      const res: AgentChatResponse = await api.chatAgent({
        message: text,
        conversation_id: activeConversationId,
      });

      setActiveConversationId(res.conversation_id);
      setConversationStatus(res.status);
      setPendingApproval(res.pending_approval);

      setMessages((prev) => [
        ...prev,
        {
          id: `assistant-${Date.now()}`,
          role: "assistant",
          content: res.reply,
          toolCalls: res.tool_calls,
          blockedActions: res.blocked_actions,
          pendingApproval: res.pending_approval,
        },
      ]);

      await loadConversations();
    } catch (err) {
      setAgentError(
        err instanceof ApiError ? err.detail : "Agent request failed."
      );
    } finally {
      setAgentLoading(false);
    }
  };

  return (
    <div className="page-stack">
      <div className="page-header">
        <div>
          <h1>Knowledge Q&amp;A &amp; AI Support Agent</h1>
          <p className="muted">
            Ask grounded questions against your organization&apos;s knowledge base or
            collaborate with the allow-listed LangGraph support agent.
          </p>
        </div>
      </div>

      <div className="two-col-workspace">
        {/* Left: Hybrid RAG Q&A */}
        <section className="card panel-card" aria-label="Knowledge Base Q&A">
          <div className="panel-header">
            <div className="panel-title">
              <BookOpen size={19} className="text-primary" />
              <h2>Knowledge Base Q&amp;A (Hybrid RAG)</h2>
            </div>
            <span className="pill pill-subtle">pgvector + FTS</span>
          </div>

          <form onSubmit={handleRagSubmit} className="form-stack">
            <div className="form-field">
              <label htmlFor="rag-query-input">Ask a support or policy question</label>
              <div className="input-row">
                <input
                  id="rag-query-input"
                  type="text"
                  value={ragQuery}
                  onChange={(e) => setRagQuery(e.target.value)}
                  placeholder="e.g. What is our SLA for enterprise billing refunds?"
                  required
                />
                <select
                  aria-label="Top K passages"
                  value={ragTopK}
                  onChange={(e) => setRagTopK(Number(e.target.value))}
                  className="select-compact"
                >
                  <option value={3}>Top 3</option>
                  <option value={5}>Top 5</option>
                  <option value={8}>Top 8</option>
                </select>
                <button
                  type="submit"
                  className="btn btn-primary"
                  disabled={ragLoading}
                >
                  <Search size={16} />
                  <span>{ragLoading ? "Searching..." : "Ask"}</span>
                </button>
              </div>
            </div>
          </form>

          {ragError && (
            <div className="alert alert-danger" role="alert">
              <AlertTriangle size={16} />
              <span>{ragError}</span>
            </div>
          )}

          {ragResult ? (
            <div className="rag-result">
              {ragResult.refused && (
                <div className="alert alert-warning" role="status">
                  <ShieldAlert size={18} />
                  <div>
                    <strong>Out-of-Scope Refusal Notice</strong>
                    <p className="mb-0">
                      This query did not meet the grounded knowledge base similarity or
                      evidence requirements, so SupportPilot AI refused to hallucinate.
                    </p>
                  </div>
                </div>
              )}

              <div className="answer-box">
                <div className="answer-meta">
                  <span className="badge badge-info">
                    <Sparkles size={13} />
                    <span>{ragResult.refused ? "Refused" : "Grounded Answer"}</span>
                  </span>
                  <span className="muted small-text">
                    <Clock size={12} /> {ragResult.latency_ms.toFixed(1)} ms
                  </span>
                </div>
                <p className="answer-text">{ragResult.answer}</p>
              </div>

              <div className="citations-section">
                <h3>Source Citations ({ragResult.citations.length})</h3>
                {ragResult.citations.length === 0 ? (
                  <p className="muted small-text">No source citations returned.</p>
                ) : (
                  <ul className="citation-list">
                    {ragResult.citations.map((c) => (
                      <li key={`${c.chunk_id}-${c.chunk_index}`} className="citation-item">
                        <div className="citation-header">
                          <span className="citation-file">
                            <FileText size={14} />
                            <strong>{c.filename}</strong>
                            <span className="muted">Chunk #{c.chunk_index}</span>
                          </span>
                          <span className="pill pill-score">
                            Cosine: {c.score.toFixed(3)}
                          </span>
                        </div>
                        <p className="citation-excerpt">{c.excerpt}</p>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
          ) : (
            <div className="empty-panel">
              <BookOpen size={28} className="muted" />
              <p className="muted">
                Submit a question to retrieve hybrid pgvector + full-text passages with
                exact source citations.
              </p>
            </div>
          )}
        </section>

        {/* Right: LangGraph AI Support Agent */}
        <section className="card panel-card agent-panel" aria-label="AI Support Agent">
          <div className="panel-header">
            <div className="panel-title">
              <Bot size={19} className="text-primary" />
              <h2>AI Support Agent (LangGraph)</h2>
            </div>
            <div className="panel-actions">
              {conversations.length > 0 && (
                <select
                  aria-label="Select conversation"
                  className="select-compact"
                  value={activeConversationId || ""}
                  onChange={(e) =>
                    e.target.value
                      ? handleSelectConversation(e.target.value)
                      : handleNewConversation()
                  }
                >
                  <option value="">New Conversation</option>
                  {conversations.map((conv) => (
                    <option key={conv.id} value={conv.id}>
                      {conv.title} ({conv.status})
                    </option>
                  ))}
                </select>
              )}
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={handleNewConversation}
              >
                <MessageSquarePlus size={15} />
                <span>New</span>
              </button>
            </div>
          </div>

          {pendingApproval && pendingApproval.status === "pending" && (
            <div className="alert alert-warning hitl-banner" role="status">
              <AlertTriangle size={18} />
              <div className="hitl-banner-body">
                <div>
                  <strong>Human Approval Required ({pendingApproval.action_name})</strong>
                  <p className="small-text mb-0">
                    Execution is paused at a PostgreSQL LangGraph checkpoint until an
                    admin or agent reviews this action.
                  </p>
                </div>
                <pre className="code-snippet">
                  {JSON.stringify(pendingApproval.action_payload, null, 2)}
                </pre>
                {(user?.role === "admin" || user?.role === "agent") && (
                  <Link to="/approvals" className="btn btn-primary btn-sm">
                    Review in Approvals Queue
                  </Link>
                )}
              </div>
            </div>
          )}

          {agentError && (
            <div className="alert alert-danger" role="alert">
              <AlertTriangle size={16} />
              <span>{agentError}</span>
            </div>
          )}

          <div className="chat-thread">
            {messages.length === 0 ? (
              <div className="empty-panel">
                <Bot size={28} className="muted" />
                <p className="muted">
                  Ask the agent to search docs, check a ticket, recommend a department,
                  create a ticket (HITL), or escalate an issue (HITL).
                </p>
              </div>
            ) : (
              messages.map((msg) => (
                <div key={msg.id} className={`chat-bubble chat-${msg.role}`}>
                  <div className="chat-bubble-role">
                    <span>{msg.role === "user" ? "You" : "SupportPilot Agent"}</span>
                  </div>
                  <p className="chat-bubble-content">{msg.content}</p>

                  {msg.toolCalls && msg.toolCalls.length > 0 && (
                    <div className="chat-tags">
                      <span className="tag-label">
                        <Wrench size={12} /> Tools:
                      </span>
                      {msg.toolCalls.map((tool, idx) => (
                        <span key={`${tool}-${idx}`} className="pill pill-tool">
                          {tool}
                        </span>
                      ))}
                    </div>
                  )}

                  {msg.blockedActions && msg.blockedActions.length > 0 && (
                    <div className="chat-tags">
                      <span className="tag-label text-danger">
                        <Ban size={12} /> Blocked Actions:
                      </span>
                      {msg.blockedActions.map((act, idx) => (
                        <span key={`${act}-${idx}`} className="pill pill-blocked">
                          {act}
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              ))
            )}
          </div>

          <form onSubmit={handleAgentSubmit} className="chat-composer">
            <input
              type="text"
              value={agentInput}
              onChange={(e) => setAgentInput(e.target.value)}
              placeholder={
                conversationStatus === "awaiting_approval"
                  ? "Conversation paused pending HITL approval..."
                  : "Message the AI support agent..."
              }
              disabled={agentLoading || conversationStatus === "awaiting_approval"}
            />
            <button
              type="submit"
              className="btn btn-primary"
              disabled={
                agentLoading ||
                !agentInput.trim() ||
                conversationStatus === "awaiting_approval"
              }
            >
              <Send size={16} />
              <span>{agentLoading ? "Sending..." : "Send"}</span>
            </button>
          </form>
        </section>
      </div>
    </div>
  );
};
