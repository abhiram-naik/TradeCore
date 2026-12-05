import { useState } from "react";
import { Navigate, useNavigate } from "react-router-dom";
import { ApiError } from "../api/client";
import { useAuth } from "../hooks/auth";
import { SimBadge } from "../components/ui";

export function AuthPage({ mode }: { mode: "login" | "register" }) {
  const { user, login, register, demo } = useAuth();
  const nav = useNavigate();
  const [username, setU] = useState("");
  const [password, setP] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  if (user) return <Navigate to="/" replace />;

  async function run(fn: () => Promise<void>) {
    setBusy(true);
    setErr(null);
    try {
      await fn();
      nav("/");
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "Something went wrong");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex min-h-full items-center justify-center p-6">
      <div className="grid w-full max-w-4xl gap-8 md:grid-cols-2">
        <div className="flex flex-col justify-center">
          <div className="flex items-center gap-3">
            <img src="/favicon.svg" alt="" className="h-10 w-10" />
            <h1 className="text-3xl font-bold tracking-tight">TradeCore</h1>
          </div>
          <p className="mt-4 text-muted">
            A simulated stock exchange. Orders are matched by a C++20 price-time priority engine, settled in PostgreSQL
            transactions, and streamed live over WebSockets.
          </p>
          <ul className="mt-4 space-y-1.5 text-sm text-muted">
            <li>• Limit, market and IOC orders with partial fills</li>
            <li>• Live order book, depth chart and trade tape</li>
            <li>• Portfolio with average cost, realised and unrealised P&amp;L</li>
          </ul>
          <div className="mt-6"><SimBadge /> <span className="text-xs text-dim">Fictional companies, simulated money only.</span></div>
        </div>
        <form className="panel flex flex-col gap-4 p-6" onSubmit={(e) => { e.preventDefault(); void run(() => (mode === "login" ? login(username, password) : register(username, password))); }}>
          <div className="flex gap-1">
            <button type="button" className={`tab ${mode === "login" ? "tab-active" : ""}`} onClick={() => nav("/login")}>Log in</button>
            <button type="button" className={`tab ${mode === "register" ? "tab-active" : ""}`} onClick={() => nav("/register")}>Create account</button>
          </div>
          <label className="text-xs text-muted">Username
            <input className="input mt-1" autoComplete="username" value={username} onChange={(e) => setU(e.target.value)} placeholder="3-32 letters, digits or _" />
          </label>
          <label className="text-xs text-muted">Password
            <input className="input mt-1" type="password" autoComplete={mode === "login" ? "current-password" : "new-password"} value={password} onChange={(e) => setP(e.target.value)} placeholder="At least 8 characters" />
          </label>
          {err && <p role="alert" className="text-sm text-sell">{err}</p>}
          <button className="btn bg-accent py-2 text-white hover:bg-accent/90" disabled={busy}>
            {mode === "login" ? "Log in" : "Create account with $100,000 simulated cash"}
          </button>
          <div className="flex items-center gap-3 text-xs text-dim"><span className="h-px flex-1 bg-line" />or<span className="h-px flex-1 bg-line" /></div>
          <button type="button" className="btn border border-line py-2 hover:bg-panel-2" disabled={busy} onClick={() => void run(demo)}>
            Try a one-click demo account
          </button>
        </form>
      </div>
    </div>
  );
}
