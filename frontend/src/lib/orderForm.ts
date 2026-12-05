import { parseCents, parseQty } from "./money";

export interface OrderDraft {
  side: "BUY" | "SELL";
  type: "LIMIT" | "MARKET";
  price: string;
  qty: string;
  ioc: boolean;
}

export interface Validated {
  ok: boolean;
  error?: string;
  body?: { side: "BUY" | "SELL"; order_type: "LIMIT" | "MARKET"; qty: number; price_cents?: number; tif: "GTC" | "IOC" };
  /** Cash a BUY will reserve (limit price x qty, or protection price x qty for market). */
  reserve?: number;
}

/** Client-side validation mirrors the server's rules (the server re-checks everything). */
export function validateOrder(d: OrderDraft, ctx: { cash: number; shares: number; bestAsk: number | null; bestBid: number | null; protectionBps?: number }): Validated {
  const qty = parseQty(d.qty);
  if (qty === null) return { ok: false, error: "Enter a whole number of shares" };
  const bps = ctx.protectionBps ?? 500;
  if (d.type === "LIMIT") {
    const price = parseCents(d.price);
    if (price === null || price <= 0) return { ok: false, error: "Enter a price with at most 2 decimals" };
    const reserve = price * qty;
    if (d.side === "BUY" && reserve > ctx.cash) return { ok: false, error: "Not enough available cash", reserve };
    if (d.side === "SELL" && qty > ctx.shares) return { ok: false, error: "Not enough shares available" };
    return { ok: true, reserve, body: { side: d.side, order_type: "LIMIT", qty, price_cents: price, tif: d.ioc ? "IOC" : "GTC" } };
  }
  if (d.side === "BUY") {
    if (ctx.bestAsk === null) return { ok: false, error: "No sellers on the book" };
    const protect = Math.ceil((ctx.bestAsk * (10_000 + bps)) / 10_000);
    const reserve = protect * qty;
    if (reserve > ctx.cash) return { ok: false, error: "Not enough cash for the 5% price protection", reserve };
    return { ok: true, reserve, body: { side: "BUY", order_type: "MARKET", qty, tif: "IOC" } };
  }
  if (ctx.bestBid === null) return { ok: false, error: "No buyers on the book" };
  if (qty > ctx.shares) return { ok: false, error: "Not enough shares available" };
  return { ok: true, body: { side: "SELL", order_type: "MARKET", qty, tif: "IOC" } };
}
