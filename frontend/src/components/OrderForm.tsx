import { useEffect, useState } from "react";
import { api, ApiError } from "../api/client";
import type { Book, Order, Portfolio } from "../api/types";
import { useAuth } from "../hooks/auth";
import { fmtCents, fmtMoney, fmtQty } from "../lib/money";
import { validateOrder, type OrderDraft } from "../lib/orderForm";

export function OrderForm({ symbol, book, portfolio, pickedPrice }: {
  symbol: string; book: Book | null; portfolio: Portfolio | null; pickedPrice: number | null;
}) {
  const { bump } = useAuth();
  const [d, setD] = useState<OrderDraft>({ side: "BUY", type: "LIMIT", price: "", qty: "10", ioc: false });
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  useEffect(() => {
    if (pickedPrice !== null) setD((x) => ({ ...x, type: "LIMIT", price: fmtCents(pickedPrice).replace(/,/g, "") }));
  }, [pickedPrice]);
  useEffect(() => setD((x) => ({ ...x, price: "" })), [symbol]);

  const holding = portfolio?.holdings.find((h) => h.symbol === symbol);
  const ctx = {
    cash: portfolio?.cash_available ?? 0,
    shares: holding?.qty_available ?? 0,
    bestAsk: book?.best_ask ?? null,
    bestBid: book?.best_bid ?? null,
  };
  const v = validateOrder(d, ctx);
  const buy = d.side === "BUY";

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!v.ok || !v.body) return;
    setBusy(true);
    setMsg(null);
    try {
      const o = await api<Order>("/api/orders", {
        method: "POST",
        json: { symbol, ...v.body },
        headers: { "Idempotency-Key": crypto.randomUUID() }, // safe to retry: server dedupes
      });
      const filled = o.filled_qty ? `, filled ${fmtQty(o.filled_qty)}` : "";
      setMsg({ ok: o.status !== "REJECTED", text: `Order #${o.id} ${o.status.replace("_", " ").toLowerCase()}${filled}` });
      bump();
    } catch (err) {
      setMsg({ ok: false, text: err instanceof ApiError ? err.message : "Request failed" });
    } finally {
      setBusy(false);
    }
  }

  const set = (p: Partial<OrderDraft>) => setD((x) => ({ ...x, ...p }));
  return (
    <form onSubmit={submit} className="flex flex-col gap-3">
      <div className="grid grid-cols-2 gap-1 rounded-md bg-bg p-1">
        {(["BUY", "SELL"] as const).map((s) => (
          <button key={s} type="button" onClick={() => set({ side: s })}
            className={`rounded py-1.5 text-sm font-semibold ${d.side === s ? (s === "BUY" ? "bg-buy text-bg" : "bg-sell text-white") : "text-muted hover:text-ink"}`}>
            {s === "BUY" ? "Buy" : "Sell"}
          </button>
        ))}
      </div>
      <div className="flex gap-1">
        {(["LIMIT", "MARKET"] as const).map((t) => (
          <button key={t} type="button" onClick={() => set({ type: t })} className={`tab ${d.type === t ? "tab-active" : ""}`}>
            {t === "LIMIT" ? "Limit" : "Market"}
          </button>
        ))}
      </div>
      {d.type === "LIMIT" && (
        <label className="text-xs text-muted">
          Limit price
          <div className="mt-1 flex gap-1">
            <input className="input num" inputMode="decimal" placeholder={book?.mid ? fmtCents(book.mid) : "0.00"}
              value={d.price} onChange={(e) => set({ price: e.target.value })} aria-label="Limit price" />
            <button type="button" className="btn-ghost border border-line text-xs" title="Use best price on the other side"
              onClick={() => { const p = buy ? book?.best_ask : book?.best_bid; if (p) set({ price: fmtCents(p).replace(/,/g, "") }); }}>
              Touch
            </button>
          </div>
        </label>
      )}
      <label className="text-xs text-muted">
        Quantity (shares)
        <input className="input num mt-1" inputMode="numeric" value={d.qty} onChange={(e) => set({ qty: e.target.value })} aria-label="Quantity" />
      </label>
      {d.type === "LIMIT" && (
        <label className="flex items-center gap-2 text-xs text-muted">
          <input type="checkbox" checked={d.ioc} onChange={(e) => set({ ioc: e.target.checked })} />
          Immediate or cancel (do not rest on the book)
        </label>
      )}
      <dl className="space-y-1 rounded-md border border-line bg-bg p-2 text-xs">
        <div className="flex justify-between"><dt className="text-dim">Available cash</dt><dd className="num">{fmtMoney(ctx.cash)}</dd></div>
        <div className="flex justify-between"><dt className="text-dim">Available {symbol}</dt><dd className="num">{fmtQty(ctx.shares)}</dd></div>
        {buy && v.reserve !== undefined && (
          <div className="flex justify-between"><dt className="text-dim">{d.type === "MARKET" ? "Reserve (incl. 5% protection)" : "Cash to reserve"}</dt><dd className="num">{fmtMoney(v.reserve)}</dd></div>
        )}
      </dl>
      <button type="submit" disabled={!v.ok || busy}
        className={`btn w-full py-2 ${buy ? "bg-buy text-bg hover:bg-buy/90" : "bg-sell text-white hover:bg-sell/90"}`}>
        {busy ? "Submitting…" : `${buy ? "Buy" : "Sell"} ${symbol}`}
      </button>
      {!v.ok && v.error && d.qty && <p className="text-xs text-warn">{v.error}</p>}
      {msg && <p role="status" className={`text-xs ${msg.ok ? "text-buy" : "text-sell"}`}>{msg.text}</p>}
    </form>
  );
}
