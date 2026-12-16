import React, { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Cpu,
  RefreshCw,
  Send,
  Sparkles,
  Ticket as TicketIcon,
} from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { api, ApiError } from "../lib/api";
import type {
  ClassifierMethod,
  TicketClassification,
  TicketOut,
  TicketStatus,
} from "../types/api";

const STATUS_OPTIONS: TicketStatus[] = [
  "open",
  "in_progress",
  "escalated",
  "resolved",
  "closed",
];

export const TicketsPage: React.FC = () => {
  const { user } = useAuth();
  const canManage = user?.role === "admin" || user?.role === "agent";

  const [subject, setSubject] = useState("");
  const [description, setDescription] = useState("");
  const [classifier, setClassifier] = useState<ClassifierMethod>("sklearn");
  const [submitting, setSubmitting] = useState(false);
  const [previewing, setPreviewing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [latestPrediction, setLatestPrediction] = useState<{
    classification: TicketClassification;
    source: ClassifierMethod;
    ticketId?: string;
  } | null>(null);

  const [tickets, setTickets] = useState<TicketOut[]>([]);
  const [loadingTickets, setLoadingTickets] = useState(true);
  const [updatingId, setUpdatingId] = useState<string | null>(null);

  const loadTickets = useCallback(async () => {
    setLoadingTickets(true);
    try {
      const data = await api.listTickets();
      setTickets(data);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to load tickets.");
    } finally {
      setLoadingTickets(false);
    }
  }, []);

  useEffect(() => {
    loadTickets();
  }, [loadTickets]);

  const handlePreviewClassify = async () => {
    if (!subject.trim() || !description.trim()) return;
    setError(null);
    setPreviewing(true);
    try {
      const prediction = await api.classifyTicket({
        subject: subject.trim(),
        description: description.trim(),
        method: classifier,
      });
      setLatestPrediction({
        classification: prediction,
        source: classifier,
      });
    } catch (err) {
      setError(
        err instanceof ApiError ? err.detail : "Classification preview failed."
      );
    } finally {
      setPreviewing(false);
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const created = await api.createTicket({
        subject: subject.trim(),
        description: description.trim(),
        classifier,
      });
      setLatestPrediction({
        classification: {
          category: created.category,
          priority: created.priority,
          sentiment: created.sentiment,
          intent: created.intent,
          department: created.department,
          summary: created.summary,
        },
        source: created.classifier_source,
        ticketId: created.id,
      });
      setSubject("");
      setDescription("");
      await loadTickets();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to submit ticket.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleStatusChange = async (ticketId: string, status: TicketStatus) => {
    setUpdatingId(ticketId);
    setError(null);
    try {
      const updated = await api.updateTicket(ticketId, { status });
      setTickets((prev) => prev.map((t) => (t.id === ticketId ? updated : t)));
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to update ticket.");
    } finally {
      setUpdatingId(null);
    }
  };

  return (
    <div className="page-stack">
      <div className="page-header">
        <div>
          <h1>Support Tickets &amp; AI Triage</h1>
          <p className="muted">
            Submit support tickets with automated Category, Priority, Sentiment, Intent,
            Department, and Summary prediction using scikit-learn or local/cloud LLM.
          </p>
        </div>
        <button
          type="button"
          className="btn btn-ghost btn-sm"
          onClick={loadTickets}
          disabled={loadingTickets}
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

      <div className="two-col-workspace">
        {/* Ticket Submission Form */}
        <section className="card panel-card">
          <div className="panel-header">
            <div className="panel-title">
              <TicketIcon size={19} className="text-primary" />
              <h2>Submit New Ticket</h2>
            </div>
          </div>

          <form onSubmit={handleSubmit} className="form-stack">
            <div className="form-field">
              <label htmlFor="ticket-subject">Subject</label>
              <input
                id="ticket-subject"
                type="text"
                required
                maxLength={255}
                value={subject}
                onChange={(e) => setSubject(e.target.value)}
                placeholder="e.g. Charged twice on enterprise monthly invoice"
              />
            </div>

            <div className="form-field">
              <label htmlFor="ticket-description">Description</label>
              <textarea
                id="ticket-description"
                required
                rows={4}
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="Describe the issue, expected behavior, and any error details..."
              />
            </div>

            <div className="form-field">
              <label htmlFor="ticket-classifier">Classifier Engine</label>
              <select
                id="ticket-classifier"
                value={classifier}
                onChange={(e) => setClassifier(e.target.value as ClassifierMethod)}
              >
                <option value="sklearn">
                  scikit-learn (TF-IDF + LogisticRegression baseline)
                </option>
                <option value="llm">
                  LLM Structured Classifier (Qwen / OpenAI / Gemini)
                </option>
              </select>
            </div>

            <div className="btn-row">
              <button
                type="button"
                className="btn btn-ghost"
                onClick={handlePreviewClassify}
                disabled={previewing || !subject.trim() || !description.trim()}
              >
                <Sparkles size={16} />
                <span>{previewing ? "Classifying..." : "Preview Classification"}</span>
              </button>
              <button
                type="submit"
                className="btn btn-primary"
                disabled={submitting}
              >
                <Send size={16} />
                <span>{submitting ? "Submitting..." : "Submit Ticket"}</span>
              </button>
            </div>
          </form>
        </section>

        {/* Predicted Triage Output */}
        <section className="card panel-card">
          <div className="panel-header">
            <div className="panel-title">
              <Cpu size={19} className="text-primary" />
              <h2>Predicted Ticket Classification</h2>
            </div>
            {latestPrediction && (
              <span className="pill pill-subtle">
                Source: {latestPrediction.source}
              </span>
            )}
          </div>

          {latestPrediction ? (
            <div className="prediction-panel">
              {latestPrediction.ticketId && (
                <div className="alert alert-success">
                  <CheckCircle2 size={16} />
                  <span>
                    Ticket created successfully (ID:{" "}
                    <code>{latestPrediction.ticketId}</code>)
                  </span>
                </div>
              )}

              <div className="prediction-grid">
                <div className="metric-mini">
                  <span className="metric-label">Category</span>
                  <span className="badge badge-info">
                    {latestPrediction.classification.category}
                  </span>
                </div>
                <div className="metric-mini">
                  <span className="metric-label">Priority</span>
                  <span
                    className={`badge priority-${latestPrediction.classification.priority}`}
                  >
                    {latestPrediction.classification.priority}
                  </span>
                </div>
                <div className="metric-mini">
                  <span className="metric-label">Sentiment</span>
                  <span className="badge badge-neutral">
                    {latestPrediction.classification.sentiment}
                  </span>
                </div>
                <div className="metric-mini">
                  <span className="metric-label">Intent</span>
                  <span className="badge badge-neutral">
                    {latestPrediction.classification.intent}
                  </span>
                </div>
                <div className="metric-mini">
                  <span className="metric-label">Department</span>
                  <span className="badge badge-org">
                    {latestPrediction.classification.department}
                  </span>
                </div>
              </div>

              <div className="summary-box">
                <span className="metric-label">Generated Summary</span>
                <p>{latestPrediction.classification.summary}</p>
              </div>
            </div>
          ) : (
            <div className="empty-panel">
              <Cpu size={28} className="muted" />
              <p className="muted">
                Submit a ticket or click &ldquo;Preview Classification&rdquo; to inspect
                predicted Category, Priority, Sentiment, Intent, Department, and Summary.
              </p>
            </div>
          )}
        </section>
      </div>

      {/* Ticket Table */}
      <section className="card">
        <div className="panel-header">
          <div className="panel-title">
            <h2>
              {canManage ? "Organization Ticket Queue" : "My Submitted Tickets"} (
              {tickets.length})
            </h2>
          </div>
        </div>

        {loadingTickets ? (
          <div className="center-state">
            <div className="spinner" />
            <p>Loading tickets...</p>
          </div>
        ) : tickets.length === 0 ? (
          <p className="muted">No tickets found yet.</p>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Subject &amp; Summary</th>
                  <th>Category</th>
                  <th>Priority</th>
                  <th>Sentiment</th>
                  <th>Intent</th>
                  <th>Department</th>
                  <th>Source</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {tickets.map((t) => (
                  <tr key={t.id}>
                    <td>
                      <div className="cell-title">{t.subject}</div>
                      <div className="cell-sub">{t.summary}</div>
                    </td>
                    <td>
                      <span className="badge badge-info">{t.category}</span>
                    </td>
                    <td>
                      <span className={`badge priority-${t.priority}`}>
                        {t.priority}
                      </span>
                    </td>
                    <td>{t.sentiment}</td>
                    <td>
                      <code>{t.intent}</code>
                    </td>
                    <td>{t.assigned_department || t.department}</td>
                    <td>
                      <span className="pill pill-subtle">{t.classifier_source}</span>
                    </td>
                    <td>
                      {canManage ? (
                        <select
                          aria-label={`Status for ${t.subject}`}
                          className="select-compact"
                          value={t.status}
                          disabled={updatingId === t.id}
                          onChange={(e) =>
                            handleStatusChange(t.id, e.target.value as TicketStatus)
                          }
                        >
                          {STATUS_OPTIONS.map((st) => (
                            <option key={st} value={st}>
                              {st}
                            </option>
                          ))}
                        </select>
                      ) : (
                        <span className={`badge status-${t.status}`}>{t.status}</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
};
