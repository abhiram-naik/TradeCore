import type { PublicTrade } from "../api/types";
import { fmtCents, fmtQty, fmtTime } from "../lib/money";
import { Empty } from "./ui";

export function TradesTape({ trades, rows = 30 }: { trades: PublicTrade[] | null; rows?: number }) {
  if (!trades) return <div className="p-4 text-sm text-dim">Loading…</div>;
  if (!trades.length) return <Empty>No trades yet</Empty>;
  return (
    <div className="text-xs">
      <div className="grid grid-cols-3 px-3 pb-1 text-[10px] uppercase tracking-wider text-dim">
        <span>Price</span><span className="text-right">Qty</span><span className="text-right">Time</span>
      </div>
      {trades.slice(0, rows).map((t) => (
        <div key={t.id} className="grid grid-cols-3 px-3 py-[3px]" title={`Aggressor: ${t.aggressor_side}`}>
          <span className={`num ${t.aggressor_side === "BUY" ? "text-buy" : "text-sell"}`}>
            {t.aggressor_side === "BUY" ? "↑" : "↓"} {fmtCents(t.price)}
          </span>
          <span className="num text-right">{fmtQty(t.qty)}</span>
          <span className="num text-right text-dim">{fmtTime(t.executed_at)}</span>
        </div>
      ))}
    </div>
  );
}
