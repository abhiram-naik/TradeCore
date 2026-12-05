import { useEffect, useRef, useState } from "react";
import { Link, NavLink, Outlet, useNavigate } from "react-router-dom";
import { useAuth } from "../hooks/auth";
import { useFetch, useTickers, useWsStatus } from "../hooks/data";
import { fmtCents, fmtMoney } from "../lib/money";
import type { Portfolio, Ticker } from "../api/types";
import { Change, SimBadge } from "./ui";
import { Toasts } from "./Toasts";

const NAV = [
  ["/", "Dashboard"],
  ["/markets", "Markets"],
  ["/trade/NOVR", "Trade"],
  ["/orders", "Orders"],
  ["/trades", "Trades"],
  ["/portfolio", "Portfolio"],
  ["/account", "Account"],
] as const;

function TickerCell({ t }: { t: Ticker }) {
  const prev = useRef(t.last_price);
  const [flash, setFlash] = useState("");
  useEffect(() => {
    if (t.last_price !== prev.current) {
      setFlash(t.last_price > prev.current ? "flash-up" : "flash-down");
      prev.current = t.last_price;
      const id = window.setTimeout(() => setFlash(""), 800);
      return () => window.clearTimeout(id);
    }
  }, [t.last_price]);
  return (
    <Link to={`/trade/${t.symbol}`} className={`flex items-center gap-2 rounded px-2 py-1 hover:bg-panel-2 ${flash}`}>
      <span className="text-xs font-semibold">{t.symbol}</span>
      <span className="num text-xs">{fmtCents(t.last_price)}</span>
      <Change bps={t.change_bps} className="text-[11px]" />
    </Link>
  );
}

export function Layout() {
  const { user, logout, userVersion } = useAuth();
  const nav = useNavigate();
  const tickers = useTickers();
  const live = useWsStatus();
  const { data: pf } = useFetch<Portfolio>(user ? "/api/portfolio" : null, [userVersion], 5000);

  return (
    <div className="flex h-full flex-col">
      <header className="border-b border-line bg-panel">
        <div className="flex items-center gap-6 px-4 py-2">
          <Link to="/" className="flex items-center gap-2">
            <img src="/favicon.svg" alt="" className="h-6 w-6" />
            <span className="text-[15px] font-bold tracking-tight">TradeCore</span>
          </Link>
          <SimBadge />
          <nav className="flex items-center gap-1">
            {NAV.map(([to, label]) => (
              <NavLink key={to} to={to} end={to === "/"}
                className={({ isActive }) => `tab ${isActive || (label === "Trade" && location.pathname.startsWith("/trade/")) ? "tab-active" : ""}`}>
                {label}
              </NavLink>
            ))}
          </nav>
          <div className="ml-auto flex items-center gap-5">
            {pf && (
              <div className="hidden items-center gap-5 text-xs md:flex">
                <div><div className="text-dim">Portfolio</div><div className="num font-semibold">{fmtMoney(pf.total_value)}</div></div>
                <div><div className="text-dim">Available cash</div><div className="num font-semibold">{fmtMoney(pf.cash_available)}</div></div>
              </div>
            )}
            <span className={`flex items-center gap-1.5 text-[11px] ${live ? "text-buy" : "text-sell"}`} title="WebSocket market data feed">
              <span className={`h-2 w-2 rounded-full ${live ? "bg-buy" : "bg-sell"}`} />
              {live ? "Live" : "Reconnecting"}
            </span>
            <div className="flex items-center gap-2 text-sm">
              <span className="text-muted">{user?.username}</span>
              <button className="btn-ghost" onClick={() => { logout(); nav("/login"); }}>Log out</button>
            </div>
          </div>
        </div>
        <div className="flex items-center gap-1 overflow-x-auto border-t border-line px-3 py-1">
          {tickers?.map((t) => <TickerCell key={t.symbol} t={t} />)}
        </div>
      </header>
      <main className="min-h-0 flex-1 overflow-auto p-4">
        <Outlet />
      </main>
      <footer className="border-t border-line px-4 py-1.5 text-[11px] text-dim">
        TradeCore is a simulation: fictional companies, simulated prices and balances, no real money. Matching by a C++20 price-time priority engine.
      </footer>
      <Toasts />
    </div>
  );
}
