import { Link } from "react-router-dom";
import type { MyTrade } from "../api/types";
import { Empty, Panel, SideTag } from "../components/ui";
import { useAuth } from "../hooks/auth";
import { useFetch } from "../hooks/data";
import { fmtCents, fmtDateTime, fmtMoney, fmtQty } from "../lib/money";

export function Trades() {
  const { userVersion } = useAuth();
  const { data } = useFetch<MyTrade[]>("/api/trades/me?limit=300", [userVersion]);
  const bought = data?.filter((t) => t.side === "BUY").reduce((a, t) => a + t.notional, 0) ?? 0;
  const sold = data?.filter((t) => t.side === "SELL").reduce((a, t) => a + t.notional, 0) ?? 0;
  return (
    <div className="mx-auto max-w-[1400px]">
      <Panel title="Trade history" bodyClass="p-0 overflow-x-auto"
        right={data && <span className="text-xs text-dim">{data.length} fills · bought {fmtMoney(bought)} · sold {fmtMoney(sold)}</span>}>
        {data && data.length ? (
          <table className="grid-table w-full">
            <thead><tr><th>Trade #</th><th>Executed</th><th>Symbol</th><th>Side</th><th className="text-right">Price</th><th className="text-right">Qty</th><th className="text-right">Notional</th><th>Role</th><th className="text-right">Order</th></tr></thead>
            <tbody>
              {data.map((t) => (
                <tr key={`${t.id}-${t.side}`}>
                  <td className="num text-dim">{t.id}</td><td className="num text-muted">{fmtDateTime(t.executed_at)}</td>
                  <td><Link className="font-semibold hover:text-accent" to={`/trade/${t.symbol}`}>{t.symbol}</Link></td>
                  <td><SideTag side={t.side} /></td><td className="num text-right">{fmtCents(t.price)}</td>
                  <td className="num text-right">{fmtQty(t.qty)}</td><td className="num text-right">{fmtCents(t.notional)}</td>
                  <td className="text-muted">{t.is_taker ? "Taker" : "Maker"}</td><td className="num text-right text-dim">#{t.order_id}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : <Empty>No executed trades yet</Empty>}
      </Panel>
    </div>
  );
}
