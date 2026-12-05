import type { ReactNode } from "react";
import { fmtBps, fmtCents } from "../lib/money";

export function Panel({ title, right, children, className = "", bodyClass = "p-3" }: {
  title?: ReactNode; right?: ReactNode; children: ReactNode; className?: string; bodyClass?: string;
}) {
  return (
    <section className={`panel flex flex-col min-h-0 ${className}`}>
      {(title || right) && (
        <header className="flex items-center justify-between gap-2 border-b border-line px-3 py-2">
          <h2 className="panel-title">{title}</h2>
          {right}
        </header>
      )}
      <div className={`min-h-0 flex-1 ${bodyClass}`}>{children}</div>
    </section>
  );
}

export function Kpi({ label, value, sub, tone }: { label: string; value: ReactNode; sub?: ReactNode; tone?: "up" | "down" }) {
  const c = tone === "up" ? "text-buy" : tone === "down" ? "text-sell" : "text-ink";
  return (
    <div className="panel px-4 py-3">
      <div className="panel-title">{label}</div>
      <div className={`num mt-1 text-2xl font-semibold ${c}`}>{value}</div>
      {sub && <div className="mt-0.5 text-xs text-muted">{sub}</div>}
    </div>
  );
}

/** Signed change with an arrow glyph, so direction is never color-only. */
export function Change({ bps, cents, className = "" }: { bps?: number; cents?: number; className?: string }) {
  const v = bps ?? cents ?? 0;
  const tone = v > 0 ? "text-buy" : v < 0 ? "text-sell" : "text-muted";
  const arrow = v > 0 ? "▲" : v < 0 ? "▼" : "•";
  return (
    <span className={`num ${tone} ${className}`}>
      {arrow} {bps !== undefined ? fmtBps(bps) : fmtCents(cents, { sign: true })}
    </span>
  );
}

export function SideTag({ side }: { side: "BUY" | "SELL" }) {
  return (
    <span className={`rounded px-1.5 py-0.5 text-[11px] font-semibold ${side === "BUY" ? "bg-buy/15 text-buy" : "bg-sell/15 text-sell"}`}>
      {side}
    </span>
  );
}

const STATUS_STYLE: Record<string, string> = {
  OPEN: "bg-accent/15 text-accent",
  PARTIALLY_FILLED: "bg-warn/15 text-warn",
  FILLED: "bg-buy/15 text-buy",
  CANCELLED: "bg-dim/20 text-muted",
  REJECTED: "bg-sell/15 text-sell",
  PENDING: "bg-dim/20 text-muted",
};
export function StatusTag({ status }: { status: string }) {
  return <span className={`rounded px-1.5 py-0.5 text-[11px] font-medium ${STATUS_STYLE[status] ?? ""}`}>{status.replace("_", " ")}</span>;
}

export function SimBadge() {
  return (
    <span title="All prices, companies and balances are simulated. No real money or real market data."
      className="rounded border border-warn/40 bg-warn/10 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-warn">
      Simulated
    </span>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="py-8 text-center text-sm text-dim">{children}</div>;
}
