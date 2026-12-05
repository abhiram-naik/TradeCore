import { Link } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import type { Portfolio as P } from "../api/types";
import { Empty, Kpi, Panel } from "../components/ui";
import { useAuth } from "../hooks/auth";
import { useFetch } from "../hooks/data";
import { avgPriceCents, fmtCents, fmtMoney, fmtQty } from "../lib/money";

const tone = (v: number) => (v > 0 ? "text-buy" : v < 0 ? "text-sell" : "text-muted");

export function Portfolio() {
  const { userVersion } = useAuth();
  const { data: pf } = useFetch<P>("/api/portfolio", [userVersion], 5000);
  if (!pf) return <Empty>Loading…</Empty>;
  // Allocation as one magnitude bar per holding plus cash: a single series, one hue.
  const alloc = [
    ...pf.holdings.filter((h) => h.market_value > 0).map((h) => ({ name: h.symbol, value: h.market_value })),
    { name: "Cash", value: pf.cash_total },
  ].sort((a, b) => b.value - a.value);
  return (
    <div className="mx-auto flex max-w-[1400px] flex-col gap-4">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
        <Kpi label="Total value" value={fmtMoney(pf.total_value)} />
        <Kpi label="Cash (available + reserved)" value={fmtMoney(pf.cash_total)} sub={`${fmtMoney(pf.cash_locked)} reserved`} />
        <Kpi label="Holdings at market" value={fmtMoney(pf.market_value)} sub={`Cost basis ${fmtMoney(pf.cost_basis)}`} />
        <Kpi label="Unrealised P&L" value={fmtMoney(pf.unrealized_pnl, { sign: true })} tone={pf.unrealized_pnl > 0 ? "up" : pf.unrealized_pnl < 0 ? "down" : undefined} />
        <Kpi label="Realised P&L" value={fmtMoney(pf.realized_pnl, { sign: true })} tone={pf.realized_pnl > 0 ? "up" : pf.realized_pnl < 0 ? "down" : undefined} />
      </div>
      <div className="grid gap-4 lg:grid-cols-[1fr_380px]">
        <Panel title="Holdings" bodyClass="p-0 overflow-x-auto">
          {pf.holdings.length ? (
            <table className="grid-table w-full">
              <thead><tr><th>Symbol</th><th className="text-right">Qty</th><th className="text-right">Reserved</th><th className="text-right">Avg cost</th><th className="text-right">Last</th>
                <th className="text-right">Market value</th><th className="text-right">Unrealised</th><th className="text-right">Realised</th></tr></thead>
              <tbody>
                {pf.holdings.map((h) => (
                  <tr key={h.symbol}>
                    <td><Link to={`/trade/${h.symbol}`} className="font-semibold hover:text-accent">{h.symbol}</Link><div className="text-[11px] text-dim">{h.name}</div></td>
                    <td className="num text-right">{fmtQty(h.qty)}</td><td className="num text-right text-muted">{fmtQty(h.qty_locked)}</td>
                    <td className="num text-right">{fmtCents(avgPriceCents(h.cost_basis, h.qty))}</td><td className="num text-right">{fmtCents(h.last_price)}</td>
                    <td className="num text-right">{fmtMoney(h.market_value)}</td>
                    <td className={`num text-right ${tone(h.unrealized_pnl)}`}>{fmtMoney(h.unrealized_pnl, { sign: true })}</td>
                    <td className={`num text-right ${tone(h.realized_pnl)}`}>{fmtMoney(h.realized_pnl, { sign: true })}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : <Empty>No holdings yet. <Link className="text-accent" to="/trade/NOVR">Buy your first shares</Link></Empty>}
        </Panel>
        <Panel title="Allocation">
          <div style={{ height: Math.max(140, alloc.length * 36) }}>
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={alloc} layout="vertical" margin={{ left: 0, right: 16, top: 4, bottom: 4 }}>
                <CartesianGrid stroke="#222936" horizontal={false} />
                <XAxis type="number" hide />
                <YAxis type="category" dataKey="name" width={52} stroke="#8a93a6" fontSize={12} tickLine={false} axisLine={false} />
                <Tooltip contentStyle={{ background: "#161b24", border: "1px solid #222936", borderRadius: 6, fontSize: 12 }} itemStyle={{ color: "#e6e9ef" }}
                  cursor={{ fill: "#ffffff08" }} formatter={(v) => [`${fmtMoney(Number(v))} (${((Number(v) * 100) / Math.max(1, pf.total_value)).toFixed(1)}%)`, "Value"]} />
                <Bar dataKey="value" fill="#5b8def" radius={[0, 4, 4, 0]} barSize={16} isAnimationActive={false} />
              </BarChart>
            </ResponsiveContainer>
          </div>
          <p className="mt-2 text-[11px] text-dim">Valued at each symbol's last traded price. Average cost = cost basis ÷ shares held.</p>
        </Panel>
      </div>
    </div>
  );
}
