import React, { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  Check,
  CheckSquare,
  Clock,
  RefreshCw,
  X,
} from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { api, ApiError } from "../lib/api";
import type { ApprovalDecisionResponse, ApprovalOut } from "../types/api";

export const ApprovalsPage: React.FC = () => {
  const { user } = useAuth();
  const canDecide = user?.role === "admin" || user?.role === "agent";

  const [approvals, setApprovals] = useState<ApprovalOut[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [submittingId, setSubmittingId] = useState<string | null>(null);
  const [lastOutcome, setLastOutcome] = useState<ApprovalDecisionResponse | null>(
    null
  );

  const loadApprovals = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await api.listApprovals();
      setApprovals(data);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to load approvals.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadApprovals();
  }, [loadApprovals]);

  const handleDecision = async (
    approvalId: string,
    decision: "approved" | "rejected"
  ) => {
    setSubmittingId(approvalId);
    setError(null);
    try {
      const res = await api.decideApproval(approvalId, {
        decision,
        note: notes[approvalId],
      });
      setLastOutcome(res);
      await loadApprovals();
    } catch (err) {
      setError(
        err instanceof ApiError ? err.detail : "Failed to submit approval decision."
      );
    } finally {
      setSubmittingId(null);
    }
  };

  return (
    <div className="page-stack">
      <div className="page-header">
        <div>
          <h1>Human-in-the-Loop (HITL) Approval Queue</h1>
          <p className="muted">
            Sensitive agent actions (<code>create_ticket</code>,{" "}
            <code>escalate</code>) pause on PostgreSQL LangGraph checkpoints until
            approved or rejected by an admin or agent.
          </p>
        </div>
        <button
          type="button"
          className="btn btn-ghost btn-sm"
          onClick={loadApprovals}
          disabled={loading}
        >
          <RefreshCw size={15} />
          <span>Refresh</span>
        </button>
      </div>

      {error && (
        <div className="alert alert-danger" role="alert">
          <AlertCircle size={16} />
          <span>{error}</span>
        </div>
      )}

      {lastOutcome && (
        <div className="alert alert-success" role="status">
          <CheckSquare size={18} />
          <div>
            <strong>
              Approval {lastOutcome.approval.status.toUpperCase()} — Conversation is now{" "}
              <code>{lastOutcome.conversation_status}</code>
            </strong>
            <p className="mb-0 small-text">{lastOutcome.assistant_reply}</p>
            {lastOutcome.created_ticket_id && (
              <p className="mb-0 small-text">
                Created Ticket ID: <code>{lastOutcome.created_ticket_id}</code>
              </p>
            )}
          </div>
        </div>
      )}

      {loading ? (
        <div className="center-state">
          <div className="spinner" />
          <p>Loading approval requests...</p>
        </div>
      ) : approvals.length === 0 ? (
        <div className="card empty-panel">
          <CheckSquare size={32} className="muted" />
          <p className="muted">No HITL approval requests found for your scope.</p>
        </div>
      ) : (
        <div className="approval-grid">
          {approvals.map((item) => (
            <article key={item.id} className="card approval-card">
              <div className="approval-header">
                <div className="approval-title-group">
                  <span className="badge badge-info">{item.action_name}</span>
                  <span className={`badge status-${item.status}`}>{item.status}</span>
                </div>
                <span className="muted small-text">
                  <Clock size={12} /> {new Date(item.created_at).toLocaleString()}
                </span>
              </div>

              <div className="approval-meta small-text muted">
                <span>
                  Conversation: <code>{item.conversation_id}</code>
                </span>
                <span>
                  Thread: <code>{item.thread_id}</code>
                </span>
              </div>

              <pre className="code-snippet">
                {JSON.stringify(item.action_payload, null, 2)}
              </pre>

              {item.reviewer_note && (
                <p className="small-text">
                  <strong>Reviewer note:</strong> {item.reviewer_note}
                </p>
              )}

              {canDecide && item.status === "pending" && (
                <div className="approval-actions">
                  <input
                    type="text"
                    placeholder="Optional reviewer note..."
                    value={notes[item.id] || ""}
                    onChange={(e) =>
                      setNotes((prev) => ({ ...prev, [item.id]: e.target.value }))
                    }
                    disabled={submittingId === item.id}
                  />
                  <div className="btn-row">
                    <button
                      type="button"
                      className="btn btn-success btn-sm"
                      disabled={submittingId === item.id}
                      onClick={() => handleDecision(item.id, "approved")}
                    >
                      <Check size={15} />
                      <span>Approve</span>
                    </button>
                    <button
                      type="button"
                      className="btn btn-danger btn-sm"
                      disabled={submittingId === item.id}
                      onClick={() => handleDecision(item.id, "rejected")}
                    >
                      <X size={15} />
                      <span>Reject</span>
                    </button>
                  </div>
                </div>
              )}
            </article>
          ))}
        </div>
      )}
    </div>
  );
};
