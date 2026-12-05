import { useState } from "react";
import { Link } from "react-router-dom";
import { api, ApiError } from "../api/client";
import type { Order } from "../api/types";
import { Empty, Panel, SideTag, StatusTag } from "../components/ui";
import { useAuth } from "../hooks/auth";
import { useFetch } from "../hooks/data";
import { avgPriceCents, fmtCents, fmtDateTime, fmtQty } from "../lib/money";

export function Orders() {
  const { userVersion, bump } = useAuth();
  const [status, setStatus] = useState<"open" | "closed" | "all">("open");
  const { data } = useFetch<Order[]>(`/api/orders?status=${status}&limit=200`, [status, userVersion]);
  const [err, setErr] = useState<string | null>(null);

  async function cancel(id: number) {
    try {
      await api(`/api/orders/${id}`, { method: "DELETE" });
      bump();
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "Cancel failed");
    }
  }

  return (
    <div className="mx-auto max-w-[1400px]">
      <Panel bodyClass="p-0 overflow-x-auto" title="Orders" right={
        <div className="flex gap-1">{(["open", "closed", "all"] as const).map((s) => (
          <button key={s} className={`tab ${status === s ? "tab-active" : ""}`} onClick={() => setStatus(s)}>{s[0].toUpperCase() + s.slice(1)}</button>))}
        </div>}>
        {err && <p className="px-3 py-2 text-sm text-sell">{err}</p>}
        {data && data.length ? (
          <table className="grid-table w-full">
            <thead>
              <tr><th>#</th><th>Created</th><th>Symbol</th><th>Side</th><th>Type</th><th className="text-right">Limit</th><th className="text-right">Qty</th>
                <th className="text-right">Filled</th><th className="text-right">Avg price</th><th>Status</th><th /></tr>
            </thead>
            <tbody>
              {data.map((o) => (
                <tr key={o.id}>
                  <td className="num text-dim">{o.id}</td>
                  <td className="num text-muted">{fmtDateTime(o.created_at)}</td>
                  <td><Link className="font-semibold hover:text-accent" to={`/trade/${o.symbol}`}>{o.symbol}</Link></td>
                  <td><SideTag side={o.side} /></td>
                  <td className="text-muted">{o.order_type} · {o.tif}</td>
                  <td className="num text-right">{o.limit_price ? fmtCents(o.limit_price) : "MKT"}</td>
                  <td className="num text-right">{fmtQty(o.qty)}</td>
                  <td className="num text-right">{fmtQty(o.filled_qty)}</td>
                  <td className="num text-right">{fmtCents(avgPriceCents(o.filled_notional, o.filled_qty))}</td>
                  <td><StatusTag status={o.status} />{o.reject_reason && <div className="text-[10px] text-dim">{o.reject_reason}</div>}</td>
                  <td className="text-right">
                    {(o.status === "OPEN" || o.status === "PARTIALLY_FILLED") && <button className="btn-ghost text-xs text-sell" onClick={() => void cancel(o.id)}>Cancel</button>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : <Empty>No {status === "all" ? "" : status} orders yet. <Link className="text-accent" to="/trade/NOVR">Place one</Link></Empty>}
      </Panel>
    </div>
  );
}
