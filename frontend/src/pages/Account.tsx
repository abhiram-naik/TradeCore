import type { Account as A, Audit, LedgerEntry } from "../api/types";
import { Empty, Kpi, Panel } from "../components/ui";
import { useAuth } from "../hooks/auth";
import { useFetch } from "../hooks/data";
import { fmtCents, fmtDateTime, fmtMoney, fmtQty } from "../lib/money";

const KIND: Record<string, string> = {
  DEPOSIT: "Initial deposit", BUY_RESERVE: "Cash reserved for buy order", BUY_RELEASE: "Reserved cash released",
  TRADE_BUY: "Bought shares", TRADE_SELL: "Sold shares", SHARE_GRANT: "Shares granted",
};

export function Account() {
  const { userVersion } = useAuth();
  const { data: acct } = useFetch<A>("/api/account", [userVersion]);
  const { data: ledger } = useFetch<LedgerEntry[]>("/api/account/ledger?limit=300", [userVersion]);
  const { data: audit, reload } = useFetch<Audit>("/api/system/audit");
  return (
    <div className="mx-auto flex max-w-[1400px] flex-col gap-4">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Kpi label="Account" value={acct?.user.username ?? "—"} sub={acct ? `Member since ${fmtDateTime(acct.user.created_at ?? acct.updated_at).slice(0, 10)}` : undefined} />
        <Kpi label="Available cash" value={fmtMoney(acct?.cash_available)} />
        <Kpi label="Reserved for open orders" value={fmtMoney(acct?.cash_locked)} />
        <div className="panel px-4 py-3">
          <div className="panel-title">Exchange consistency audit</div>
          <div className={`mt-1 text-lg font-semibold ${audit?.ok ? "text-buy" : audit ? "text-sell" : ""}`}>{audit ? (audit.ok ? "✓ All checks pass" : "✗ Violations found") : "…"}</div>
          <button className="text-xs text-accent" onClick={() => void reload()}>Run again</button>
          {audit && <div className="mt-1 text-[11px] text-dim">{Object.keys(audit.checks).length} invariants: cash &amp; share conservation, reserved balances, engine book = database</div>}
        </div>
      </div>
      <Panel title="Transaction history (cash ledger)" bodyClass="p-0 overflow-x-auto">
        {ledger && ledger.length ? (
          <table className="grid-table w-full">
            <thead><tr><th>Time</th><th>Entry</th><th>Symbol</th><th className="text-right">Available Δ</th><th className="text-right">Reserved Δ</th><th className="text-right">Shares Δ</th><th className="text-right">Available after</th><th className="text-right">Ref</th></tr></thead>
            <tbody>
              {ledger.map((e) => (
                <tr key={e.id}>
                  <td className="num text-muted">{fmtDateTime(e.created_at)}</td><td>{KIND[e.kind] ?? e.kind}</td><td>{e.symbol ?? ""}</td>
                  <td className={`num text-right ${e.cash_delta > 0 ? "text-buy" : e.cash_delta < 0 ? "text-sell" : "text-dim"}`}>{e.cash_delta ? fmtCents(e.cash_delta, { sign: true }) : "—"}</td>
                  <td className="num text-right text-muted">{e.locked_delta ? fmtCents(e.locked_delta, { sign: true }) : "—"}</td>
                  <td className="num text-right">{e.qty_delta ? (e.qty_delta > 0 ? "+" : "") + fmtQty(e.qty_delta) : "—"}</td>
                  <td className="num text-right">{fmtCents(e.cash_after)}</td>
                  <td className="num text-right text-dim">{e.trade_id ? `trade #${e.trade_id}` : e.order_id ? `order #${e.order_id}` : ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : <Empty>No entries</Empty>}
      </Panel>
    </div>
  );
}
