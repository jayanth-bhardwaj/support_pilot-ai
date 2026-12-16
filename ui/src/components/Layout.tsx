import React from "react";
import { NavLink, Outlet, useNavigate } from "react-router-dom";
import {
  Bot,
  Building2,
  CheckSquare,
  LayoutDashboard,
  LogOut,
  Shield,
  Ticket,
} from "lucide-react";
import { useAuth } from "../context/AuthContext";

export const Layout: React.FC = () => {
  const { user, organization, logout } = useAuth();
  const navigate = useNavigate();

  const handleLogout = () => {
    logout();
    navigate("/login");
  };

  return (
    <div className="app-shell">
      <header className="navbar">
        <div className="navbar-inner">
          <NavLink to="/" className="brand">
            <span className="brand-icon">
              <Bot size={20} />
            </span>
            <span className="brand-text">
              SupportPilot <span className="brand-accent">AI</span>
            </span>
          </NavLink>

          {user && (
            <nav className="nav-links" aria-label="Primary Navigation">
              <NavLink
                to="/"
                end
                className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}
              >
                <Bot size={16} />
                <span>Q&amp;A &amp; Agent</span>
              </NavLink>
              <NavLink
                to="/tickets"
                className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}
              >
                <Ticket size={16} />
                <span>Tickets</span>
              </NavLink>
              <NavLink
                to="/approvals"
                className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}
              >
                <CheckSquare size={16} />
                <span>Approvals</span>
              </NavLink>
              {user.role === "admin" && (
                <NavLink
                  to="/admin"
                  className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}
                >
                  <LayoutDashboard size={16} />
                  <span>Admin Dashboard</span>
                </NavLink>
              )}
            </nav>
          )}

          <div className="nav-right">
            {user ? (
              <div className="user-session">
                {organization && (
                  <span className="badge badge-org" title={`Org Slug: ${organization.slug}`}>
                    <Building2 size={13} />
                    <span>{organization.name}</span>
                    <code className="slug-tag">{organization.slug}</code>
                  </span>
                )}
                <span className={`badge badge-role role-${user.role}`}>
                  <Shield size={13} />
                  <span>{user.role.toUpperCase()}</span>
                </span>
                <span className="user-email" title={user.full_name}>
                  {user.email}
                </span>
                <button
                  type="button"
                  onClick={handleLogout}
                  className="btn btn-ghost btn-sm"
                  title="Sign out"
                >
                  <LogOut size={15} />
                  <span>Sign Out</span>
                </button>
              </div>
            ) : (
              <div className="auth-nav-actions">
                <NavLink to="/login" className="btn btn-ghost btn-sm">
                  Sign In
                </NavLink>
                <NavLink to="/register" className="btn btn-primary btn-sm">
                  Get Started
                </NavLink>
              </div>
            )}
          </div>
        </div>
      </header>

      <main className="main-content">
        <Outlet />
      </main>
    </div>
  );
};
