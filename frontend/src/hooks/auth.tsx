import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { api, setUnauthorizedHandler, tokenStore } from "../api/client";
import type { AuthResponse, User } from "../api/types";
import { wsManager } from "../api/ws";

interface AuthState {
  user: User | null;
  ready: boolean;
  /** Increments whenever the server pushes an order/fill event for this user,
   *  so pages can refetch balances without polling. */
  userVersion: number;
  login: (username: string, password: string) => Promise<void>;
  register: (username: string, password: string) => Promise<void>;
  demo: () => Promise<void>;
  logout: () => void;
  bump: () => void;
}

const Ctx = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [ready, setReady] = useState(false);
  const [userVersion, setUserVersion] = useState(0);

  const logout = useCallback(() => {
    tokenStore.clear();
    setUser(null);
    wsManager.setToken(null);
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(logout);
    const t = tokenStore.get();
    if (!t) {
      setReady(true);
      wsManager.setToken(null);
      return;
    }
    api<User>("/api/auth/me")
      .then((u) => {
        setUser(u);
        wsManager.setToken(t);
      })
      .catch(() => logout())
      .finally(() => setReady(true));
  }, [logout]);

  useEffect(() => {
    if (!user) return;
    return wsManager.subscribe("user", () => setUserVersion((v) => v + 1));
  }, [user]);

  const accept = useCallback((r: AuthResponse) => {
    tokenStore.set(r.access_token);
    setUser(r.user);
    wsManager.setToken(r.access_token);
  }, []);

  const value = useMemo<AuthState>(
    () => ({
      user,
      ready,
      userVersion,
      login: async (username, password) => accept(await api<AuthResponse>("/api/auth/login", { method: "POST", json: { username, password } })),
      register: async (username, password) => accept(await api<AuthResponse>("/api/auth/register", { method: "POST", json: { username, password } })),
      demo: async () => accept(await api<AuthResponse>("/api/auth/demo", { method: "POST" })),
      logout,
      bump: () => setUserVersion((v) => v + 1),
    }),
    [user, ready, userVersion, accept, logout],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useAuth(): AuthState {
  const v = useContext(Ctx);
  if (!v) throw new Error("useAuth outside AuthProvider");
  return v;
}
