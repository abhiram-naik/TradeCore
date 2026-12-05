import type { Book, Level } from "../api/types";
import { fmtCents, fmtQty } from "../lib/money";

function Row({ lv, max, side, onPick }: { lv: Level; max: number; side: "bid" | "ask"; onPick?: (p: number) => void }) {
  const pct = max ? Math.max(2, Math.round((lv.qty / max) * 100)) : 0;
  return (
    <button type="button" onClick={() => onPick?.(lv.price)}
      className="relative grid w-full grid-cols-3 px-3 py-[3px] text-left text-xs hover:bg-panel-2"
      title={`${lv.orders} order${lv.orders === 1 ? "" : "s"} at ${fmtCents(lv.price)}`}>
      <span className={`absolute inset-y-0 right-0 ${side === "bid" ? "bg-buy/12" : "bg-sell/12"}`} style={{ width: `${pct}%` }} />
      <span className={`num relative ${side === "bid" ? "text-buy" : "text-sell"}`}>{fmtCents(lv.price)}</span>
      <span className="num relative text-right">{fmtQty(lv.qty)}</span>
      <span className="num relative text-right text-dim">{lv.orders}</span>
    </button>
  );
}

/** Price ladder: asks (lowest at the bottom, next to the spread) above bids. */
export function OrderBookView({ book, rows = 12, onPick }: { book: Book | null; rows?: number; onPick?: (p: number) => void }) {
  if (!book) return <div className="p-4 text-sm text-dim">Loading book…</div>;
  const asks = book.asks.slice(0, rows);
  const bids = book.bids.slice(0, rows);
  const max = Math.max(1, ...asks.map((l) => l.qty), ...bids.map((l) => l.qty));
  const spreadBps = book.spread !== null && book.mid ? Math.round((book.spread * 10_000) / book.mid) : null;
  return (
    <div className="flex h-full flex-col">
      <div className="grid grid-cols-3 px-3 pb-1 text-[10px] uppercase tracking-wider text-dim">
        <span>Price</span><span className="text-right">Qty</span><span className="text-right">Orders</span>
      </div>
      <div className="flex flex-1 flex-col justify-end">
        {[...asks].reverse().map((l) => <Row key={`a${l.price}`} lv={l} max={max} side="ask" onPick={onPick} />)}
      </div>
      <div className="my-1 flex items-center justify-between border-y border-line bg-panel-2 px-3 py-1.5 text-xs">
        <span className="text-dim">Spread</span>
        <span className="num">{book.spread !== null ? fmtCents(book.spread) : "—"}{spreadBps !== null && <span className="text-dim"> ({(spreadBps / 100).toFixed(2)}%)</span>}</span>
        <span className="text-dim">Mid <span className="num text-ink">{book.mid !== null ? fmtCents(book.mid) : "—"}</span></span>
      </div>
      <div className="flex-1">
        {bids.map((l) => <Row key={`b${l.price}`} lv={l} max={max} side="bid" onPick={onPick} />)}
      </div>
    </div>
  );
}
