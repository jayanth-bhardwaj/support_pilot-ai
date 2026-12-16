import React from "react";
import { Navigate, useLocation } from "react-router-dom";
import { ShieldAlert } from "lucide-react";
import { useAuth } from "../context/AuthContext";
import type { Role } from "../types/api";

interface ProtectedRouteProps {
  children: React.ReactNode;
  allowedRoles?: Role[];
}

export const ProtectedRoute: React.FC<ProtectedRouteProps> = ({
  children,
  allowedRoles,
}) => {
  const { user, loading } = useAuth();
  const location = useLocation();

  if (loading) {
    return (
      <div className="center-state">
        <div className="spinner" />
        <p>Verifying session...</p>
      </div>
    );
  }

  if (!user) {
    return <Navigate to="/login" state={{ from: location }} replace />;
  }

  if (allowedRoles && !allowedRoles.includes(user.role)) {
    return (
      <div className="card access-denied">
        <ShieldAlert size={36} className="text-danger" />
        <h2>Access Restricted</h2>
        <p>
          Your current role (<strong>{user.role}</strong>) does not have permission to
          access this area. Required role: {allowedRoles.join(" or ")}.
        </p>
      </div>
    );
  }

  return <>{children}</>;
};
