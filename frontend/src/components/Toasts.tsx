import { useState } from "react";
import { useChannel } from "../hooks/data";
import { fmtCents, fmtQty } from "../lib/money";

interface Fill { id: number; symbol: string; side: "BUY" | "SELL"; price: number; qty: number }

/** Pops a notification for every fill pushed on the private `user` channel. */
export function Toasts() {
  const [items, setItems] = useState<(Fill & { key: number })[]>([]);
  useChannel<Fill>("user", (data, type) => {
    if (type !== "fill") return;
    const key = Date.now() + Math.random();
    setItems((xs) => [...xs.slice(-3), { ...data, key }]);
    window.setTimeout(() => setItems((xs) => xs.filter((x) => x.key !== key)), 5000);
  });
  return (
    <div className="pointer-events-none fixed bottom-10 right-4 z-50 flex flex-col gap-2">
      {items.map((f) => (
        <div key={f.key} role="status" className={`panel pointer-events-auto border-l-4 px-4 py-2 text-sm shadow-lg ${f.side === "BUY" ? "border-l-buy" : "border-l-sell"}`}>
          <span className="font-semibold">{f.side === "BUY" ? "Bought" : "Sold"} {fmtQty(f.qty)} {f.symbol}</span>
          <span className="num text-muted"> @ {fmtCents(f.price)}</span>
        </div>
      ))}
    </div>
  );
}
