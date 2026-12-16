import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
import { api, getStoredToken, setStoredToken } from "../lib/api";
import type { AuthTokenResponse, OrganizationOut, UserOut } from "../types/api";

const USER_STORAGE_KEY = "supportpilot_user";
const ORG_STORAGE_KEY = "supportpilot_org";

interface AuthContextValue {
  user: UserOut | null;
  organization: OrganizationOut | null;
  token: string | null;
  loading: boolean;
  login: (payload: {
    email: string;
    password: string;
    organization_slug?: string;
  }) => Promise<AuthTokenResponse>;
  registerOrg: (payload: {
    organization_name: string;
    organization_slug: string;
    admin_email: string;
    admin_password: string;
    admin_full_name: string;
  }) => Promise<AuthTokenResponse>;
  registerCustomer: (payload: {
    organization_slug: string;
    email: string;
    password: string;
    full_name: string;
  }) => Promise<AuthTokenResponse>;
  logout: () => void;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

function loadJson<T>(key: string): T | null {
  try {
    const raw = localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : null;
  } catch {
    return null;
  }
}

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [token, setToken] = useState<string | null>(() => getStoredToken());
  const [user, setUser] = useState<UserOut | null>(() => loadJson<UserOut>(USER_STORAGE_KEY));
  const [organization, setOrganization] = useState<OrganizationOut | null>(() =>
    loadJson<OrganizationOut>(ORG_STORAGE_KEY)
  );
  const [loading, setLoading] = useState<boolean>(() => Boolean(getStoredToken()));

  const persistSession = useCallback((auth: AuthTokenResponse) => {
    setStoredToken(auth.access_token);
    localStorage.setItem(USER_STORAGE_KEY, JSON.stringify(auth.user));
    localStorage.setItem(ORG_STORAGE_KEY, JSON.stringify(auth.organization));
    setToken(auth.access_token);
    setUser(auth.user);
    setOrganization(auth.organization);
  }, []);

  const logout = useCallback(() => {
    setStoredToken(null);
    localStorage.removeItem(USER_STORAGE_KEY);
    localStorage.removeItem(ORG_STORAGE_KEY);
    setToken(null);
    setUser(null);
    setOrganization(null);
  }, []);

  useEffect(() => {
    let active = true;
    const existingToken = getStoredToken();
    if (!existingToken) {
      setLoading(false);
      return;
    }

    api
      .getMe()
      .then((freshUser) => {
        if (!active) return;
        setUser(freshUser);
        localStorage.setItem(USER_STORAGE_KEY, JSON.stringify(freshUser));
      })
      .catch(() => {
        if (!active) return;
        logout();
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, [logout]);

  const login = useCallback(
    async (payload: { email: string; password: string; organization_slug?: string }) => {
      const auth = await api.login(payload);
      persistSession(auth);
      return auth;
    },
    [persistSession]
  );

  const registerOrg = useCallback(
    async (payload: {
      organization_name: string;
      organization_slug: string;
      admin_email: string;
      admin_password: string;
      admin_full_name: string;
    }) => {
      const auth = await api.registerOrg(payload);
      persistSession(auth);
      return auth;
    },
    [persistSession]
  );

  const registerCustomer = useCallback(
    async (payload: {
      organization_slug: string;
      email: string;
      password: string;
      full_name: string;
    }) => {
      const auth = await api.registerCustomer(payload);
      persistSession(auth);
      return auth;
    },
    [persistSession]
  );

  return (
    <AuthContext.Provider
      value={{
        user,
        organization,
        token,
        loading,
        login,
        registerOrg,
        registerCustomer,
        logout,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
};

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used within an AuthProvider");
  }
  return ctx;
}
