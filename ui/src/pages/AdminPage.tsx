import React, { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  BarChart3,
  Clock,
  Coins,
  FileUp,
  HelpCircle,
  MessageSquare,
  RefreshCw,
  ShieldCheck,
  Ticket,
  Trash2,
  UserPlus,
} from "lucide-react";
import { api, ApiError } from "../lib/api";
import type { AdminDashboardMetrics, DocumentOut, Role } from "../types/api";

export const AdminPage: React.FC = () => {
  const [metrics, setMetrics] = useState<AdminDashboardMetrics | null>(null);
  const [documents, setDocuments] = useState<DocumentOut[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Upload state
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [uploadSuccess, setUploadSuccess] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);

  // User creation state
  const [newEmail, setNewEmail] = useState("");
  const [newName, setNewName] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [newRole, setNewRole] = useState<Role>("agent");
  const [creatingUser, setCreatingUser] = useState(false);
  const [userNotice, setUserNotice] = useState<string | null>(null);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [dashboardData, docsData] = await Promise.all([
        api.getAdminDashboard(),
        api.listDocuments(),
      ]);
      setMetrics(dashboardData);
      setDocuments(docsData);
    } catch (err) {
      setError(
        err instanceof ApiError ? err.detail : "Failed to load admin dashboard."
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  const handleUpload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedFile) return;
    setUploading(true);
    setError(null);
    setUploadSuccess(null);
    try {
      const doc = await api.uploadDocument(selectedFile);
      setUploadSuccess(
        `Uploaded "${doc.filename}" (${doc.status}). Redis worker will chunk and index it asynchronously.`
      );
      setSelectedFile(null);
      const fileInput = document.getElementById("kb-file-input") as HTMLInputElement | null;
      if (fileInput) fileInput.value = "";
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Document upload failed.");
    } finally {
      setUploading(false);
    }
  };

  const handleDeleteDoc = async (docId: string) => {
    setDeletingId(docId);
    setError(null);
    try {
      await api.deleteDocument(docId);
      setDocuments((prev) => prev.filter((d) => d.id !== docId));
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to delete document.");
    } finally {
      setDeletingId(null);
    }
  };

  const handleCreateUser = async (e: React.FormEvent) => {
    e.preventDefault();
    setCreatingUser(true);
    setUserNotice(null);
    setError(null);
    try {
      const created = await api.createUser({
        email: newEmail.trim(),
        full_name: newName.trim(),
        password: newPassword,
        role: newRole,
      });
      setUserNotice(`Created ${created.role} user: ${created.email}`);
      setNewEmail("");
      setNewName("");
      setNewPassword("");
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to create user.");
    } finally {
      setCreatingUser(false);
    }
  };

  return (
    <div className="page-stack">
      <div className="page-header">
        <div>
          <h1>Admin Dashboard &amp; Knowledge Base</h1>
          <p className="muted">
            Tenant-isolated PostgreSQL analytics, AI answer quality, token usage, and
            async document ingestion controls.
          </p>
        </div>
        <button
          type="button"
          className="btn btn-ghost btn-sm"
          onClick={loadAll}
          disabled={loading}
        >
          <RefreshCw size={15} />
          <span>Refresh Metrics</span>
        </button>
      </div>

      {error && (
        <div className="alert alert-danger" role="alert">
          <AlertCircle size={16} />
          <span>{error}</span>
        </div>
      )}

      {loading && !metrics ? (
        <div className="center-state">
          <div className="spinner" />
          <p>Loading PostgreSQL analytics...</p>
        </div>
      ) : (
        metrics && (
          <>
            {/* 7 Core Admin Metrics */}
            <section className="kpi-grid" aria-label="Admin Metrics">
              <div className="card kpi-card">
                <div className="kpi-head">
                  <span>Total Conversations</span>
                  <MessageSquare size={18} className="text-primary" />
                </div>
                <div className="kpi-value">{metrics.total_conversations}</div>
              </div>

              <div className="card kpi-card">
                <div className="kpi-head">
                  <span>Tickets Generated</span>
                  <Ticket size={18} className="text-primary" />
                </div>
                <div className="kpi-value">{metrics.tickets_generated}</div>
              </div>

              <div className="card kpi-card">
                <div className="kpi-head">
                  <span>AI Answer Quality</span>
                  <ShieldCheck size={18} className="text-primary" />
                </div>
                <div className="kpi-value">
                  {(metrics.ai_answer_quality.grounded_rate * 100).toFixed(1)}%
                  <span className="kpi-unit">grounded</span>
                </div>
                <div className="kpi-sub">
                  Refusal: {(metrics.ai_answer_quality.refusal_rate * 100).toFixed(1)}% ·
                  Avg Score:{" "}
                  {metrics.ai_answer_quality.avg_top_score !== null
                    ? metrics.ai_answer_quality.avg_top_score.toFixed(3)
                    : "N/A"}
                </div>
              </div>

              <div className="card kpi-card">
                <div className="kpi-head">
                  <span>Average Latency</span>
                  <Clock size={18} className="text-primary" />
                </div>
                <div className="kpi-value">
                  {metrics.average_latency_ms.toFixed(1)}
                  <span className="kpi-unit">ms</span>
                </div>
              </div>

              <div className="card kpi-card">
                <div className="kpi-head">
                  <span>Token Usage &amp; Cost</span>
                  <Coins size={18} className="text-primary" />
                </div>
                <div className="kpi-value">
                  {metrics.token_usage.total_tokens.toLocaleString()}
                  <span className="kpi-unit">tokens</span>
                </div>
                <div className="kpi-sub">
                  Prompt: {metrics.token_usage.prompt_tokens.toLocaleString()} ·
                  Completion: {metrics.token_usage.completion_tokens.toLocaleString()} ·
                  Est. Cost: ${metrics.token_usage.estimated_cost_usd.toFixed(4)}
                </div>
              </div>
            </section>

            {/* Top Questions & Unresolved Queries */}
            <div className="two-col-workspace">
              <section className="card panel-card">
                <div className="panel-header">
                  <div className="panel-title">
                    <BarChart3 size={18} className="text-primary" />
                    <h2>Top Questions</h2>
                  </div>
                </div>
                {metrics.top_questions.length === 0 ? (
                  <p className="muted">No RAG queries recorded yet.</p>
                ) : (
                  <ul className="metric-list">
                    {metrics.top_questions.map((q, idx) => (
                      <li key={`${q.query}-${idx}`} className="metric-list-item">
                        <span>{q.query}</span>
                        <span className="pill pill-subtle">{q.count}x</span>
                      </li>
                    ))}
                  </ul>
                )}
              </section>

              <section className="card panel-card">
                <div className="panel-header">
                  <div className="panel-title">
                    <HelpCircle size={18} className="text-primary" />
                    <h2>Unresolved Queries ({metrics.unresolved_query_count})</h2>
                  </div>
                </div>
                {metrics.unresolved_queries.length === 0 ? (
                  <p className="muted">No unresolved/refused queries recorded.</p>
                ) : (
                  <ul className="metric-list">
                    {metrics.unresolved_queries.map((uq) => (
                      <li key={uq.id} className="metric-list-item">
                        <div>
                          <div>{uq.query}</div>
                          <div className="small-text muted">
                            {new Date(uq.created_at).toLocaleString()}
                          </div>
                        </div>
                        <span className="pill pill-blocked">
                          Score:{" "}
                          {uq.top_score !== null ? uq.top_score.toFixed(3) : "N/A"}
                        </span>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            </div>
          </>
        )
      )}

      {/* Knowledge Base Document Upload & Status List */}
      <section className="card">
        <div className="panel-header">
          <div className="panel-title">
            <FileUp size={19} className="text-primary" />
            <h2>Knowledge Base Documents ({documents.length})</h2>
          </div>
          <span className="muted small-text">
            Supports PDF, DOCX, XLSX, Markdown (.md), and TXT (max 25 MB)
          </span>
        </div>

        {uploadSuccess && (
          <div className="alert alert-success" role="status">
            <span>{uploadSuccess}</span>
          </div>
        )}

        <form onSubmit={handleUpload} className="upload-bar">
          <input
            id="kb-file-input"
            type="file"
            accept=".pdf,.docx,.xlsx,.md,.markdown,.txt"
            onChange={(e) => setSelectedFile(e.target.files?.[0] || null)}
          />
          <button
            type="submit"
            className="btn btn-primary"
            disabled={!selectedFile || uploading}
          >
            <FileUp size={16} />
            <span>{uploading ? "Uploading..." : "Upload Document"}</span>
          </button>
        </form>

        {documents.length === 0 ? (
          <p className="muted">No documents uploaded yet.</p>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Filename</th>
                  <th>Type</th>
                  <th>Status</th>
                  <th>Chunks</th>
                  <th>Error</th>
                  <th>Uploaded</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {documents.map((doc) => (
                  <tr key={doc.id}>
                    <td className="cell-title">{doc.filename}</td>
                    <td>
                      <code>{doc.file_type}</code>
                    </td>
                    <td>
                      <span className={`badge status-${doc.status}`}>{doc.status}</span>
                    </td>
                    <td>{doc.chunk_count}</td>
                    <td className="small-text text-danger">
                      {doc.error_message || "—"}
                    </td>
                    <td className="small-text muted">
                      {new Date(doc.created_at).toLocaleString()}
                    </td>
                    <td>
                      <button
                        type="button"
                        className="btn btn-danger btn-sm"
                        disabled={deletingId === doc.id}
                        onClick={() => handleDeleteDoc(doc.id)}
                        title="Delete document"
                      >
                        <Trash2 size={14} />
                        <span>{deletingId === doc.id ? "Deleting..." : "Delete"}</span>
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Org User Provisioning */}
      <section className="card">
        <div className="panel-header">
          <div className="panel-title">
            <UserPlus size={19} className="text-primary" />
            <h2>Provision Organization User</h2>
          </div>
        </div>

        {userNotice && (
          <div className="alert alert-success" role="status">
            <span>{userNotice}</span>
          </div>
        )}

        <form onSubmit={handleCreateUser} className="inline-user-form">
          <input
            type="text"
            required
            placeholder="Full name"
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
          />
          <input
            type="email"
            required
            placeholder="Email address"
            value={newEmail}
            onChange={(e) => setNewEmail(e.target.value)}
          />
          <input
            type="password"
            required
            placeholder="Temporary password"
            value={newPassword}
            onChange={(e) => setNewPassword(e.target.value)}
          />
          <select
            aria-label="User role"
            value={newRole}
            onChange={(e) => setNewRole(e.target.value as Role)}
          >
            <option value="agent">agent</option>
            <option value="admin">admin</option>
            <option value="customer">customer</option>
          </select>
          <button type="submit" className="btn btn-primary" disabled={creatingUser}>
            <UserPlus size={16} />
            <span>{creatingUser ? "Creating..." : "Create User"}</span>
          </button>
        </form>
      </section>
    </div>
  );
};
