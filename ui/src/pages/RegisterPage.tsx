import React, { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { AlertCircle, Building2, UserPlus } from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { ApiError } from "../lib/api";

type RegisterMode = "org" | "customer";

export const RegisterPage: React.FC = () => {
  const { registerOrg, registerCustomer } = useAuth();
  const navigate = useNavigate();

  const [mode, setMode] = useState<RegisterMode>("org");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  // Org fields
  const [orgName, setOrgName] = useState("");
  const [orgSlug, setOrgSlug] = useState("");
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");

  const handleOrgNameChange = (val: string) => {
    setOrgName(val);
    if (!orgSlug || orgSlug === slugify(orgName)) {
      setOrgSlug(slugify(val));
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      if (mode === "org") {
        await registerOrg({
          organization_name: orgName.trim(),
          organization_slug: orgSlug.trim().toLowerCase(),
          admin_email: email.trim(),
          admin_password: password,
          admin_full_name: fullName.trim(),
        });
      } else {
        await registerCustomer({
          organization_slug: orgSlug.trim().toLowerCase(),
          email: email.trim(),
          password,
          full_name: fullName.trim(),
        });
      }
      navigate("/", { replace: true });
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.detail);
      } else {
        setError("Registration failed. Please verify the entered details.");
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="auth-container">
      <div className="card auth-card">
        <div className="auth-header">
          <div className="auth-icon">
            {mode === "org" ? <Building2 size={22} /> : <UserPlus size={22} />}
          </div>
          <h1>{mode === "org" ? "Register Organization" : "Customer Sign Up"}</h1>
          <p className="muted">
            {mode === "org"
              ? "Provision a new isolated tenant workspace and admin account."
              : "Join an existing organization workspace as a customer."}
          </p>
        </div>

        <div className="segmented-tabs" role="tablist">
          <button
            type="button"
            role="tab"
            aria-selected={mode === "org"}
            className={`seg-tab ${mode === "org" ? "active" : ""}`}
            onClick={() => {
              setMode("org");
              setError(null);
            }}
          >
            New Organization (Admin)
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "customer"}
            className={`seg-tab ${mode === "customer" ? "active" : ""}`}
            onClick={() => {
              setMode("customer");
              setError(null);
            }}
          >
            Join Org (Customer)
          </button>
        </div>

        {error && (
          <div className="alert alert-danger" role="alert">
            <AlertCircle size={16} />
            <span>{error}</span>
          </div>
        )}

        <form onSubmit={handleSubmit} className="form-stack">
          {mode === "org" && (
            <div className="form-field">
              <label htmlFor="reg-org-name">Organization Name</label>
              <input
                id="reg-org-name"
                type="text"
                required
                value={orgName}
                onChange={(e) => handleOrgNameChange(e.target.value)}
                placeholder="Acme Cloud Inc."
              />
            </div>
          )}

          <div className="form-field">
            <label htmlFor="reg-org-slug">Organization Slug</label>
            <input
              id="reg-org-slug"
              type="text"
              required
              value={orgSlug}
              onChange={(e) => setOrgSlug(e.target.value)}
              placeholder="acme-cloud"
            />
          </div>

          <div className="form-field">
            <label htmlFor="reg-full-name">Full Name</label>
            <input
              id="reg-full-name"
              type="text"
              required
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
              placeholder="Alex Rivera"
            />
          </div>

          <div className="form-field">
            <label htmlFor="reg-email">Email Address</label>
            <input
              id="reg-email"
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="alex@acme.com"
            />
          </div>

          <div className="form-field">
            <label htmlFor="reg-password">Password</label>
            <input
              id="reg-password"
              type="password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Create a strong password"
            />
          </div>

          <button type="submit" className="btn btn-primary btn-block" disabled={submitting}>
            {submitting
              ? "Creating account..."
              : mode === "org"
                ? "Create Organization & Sign In"
                : "Create Customer Account"}
          </button>
        </form>

        <div className="auth-footer">
          <span className="muted">Already have an account?</span>{" "}
          <Link to="/login">Sign in</Link>
        </div>
      </div>
    </div>
  );
};

function slugify(value: string): string {
  return value
    .toLowerCase()
    .trim()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
}
