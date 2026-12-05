import { useState } from "react";
import { Link } from "react-router-dom";
import type { Candle, Portfolio } from "../api/types";
import { DepthChart, PriceChart } from "../components/Charts";
import { OrderBookView } from "../components/OrderBook";
import { TradesTape } from "../components/TradesTape";
import { Change, Kpi, Panel } from "../components/ui";
import { useAuth } from "../hooks/auth";
import { useBook, useFetch, useMarketTrades, useTickers } from "../hooks/data";
import { fmtCents, fmtCompact, fmtMoney, fmtQty } from "../lib/money";

export function Dashboard() {
  const { userVersion } = useAuth();
  const tickers = useTickers();
  const [sym, setSym] = useState("NOVR");
  const { data: pf } = useFetch<Portfolio>("/api/portfolio", [userVersion], 5000);
  const book = useBook(sym, 15);
  const trades = useMarketTrades(sym, 25);
  const { data: candles } = useFetch<Candle[]>(`/api/instruments/${sym}/candles?interval=1m&limit=90`, [sym], 10_000);
  const pnl = pf ? pf.unrealized_pnl + pf.realized_pnl : 0;

  return (
    <div className="mx-auto flex max-w-[1600px] flex-col gap-4">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Kpi label="Portfolio value" value={pf ? fmtMoney(pf.total_value) : "—"} sub="Cash + holdings at last price" />
        <Kpi label="Available cash" value={pf ? fmtMoney(pf.cash_available) : "—"} sub={pf ? `${fmtMoney(pf.cash_locked)} reserved for open orders` : undefined} />
        <Kpi label="Holdings value" value={pf ? fmtMoney(pf.market_value) : "—"} sub={pf ? `${pf.holdings.length} position${pf.holdings.length === 1 ? "" : "s"}` : undefined} />
        <Kpi label="Total P&L" value={pf ? fmtMoney(pnl, { sign: true }) : "—"} tone={pnl > 0 ? "up" : pnl < 0 ? "down" : undefined}
          sub={pf ? `Realised ${fmtMoney(pf.realized_pnl, { sign: true })} · Unrealised ${fmtMoney(pf.unrealized_pnl, { sign: true })}` : undefined} />
      </div>

      <div className="grid gap-4 xl:grid-cols-[1fr_340px]">
        <Panel title="Markets" bodyClass="p-0 overflow-x-auto" right={<Link to="/markets" className="text-xs text-accent">All markets →</Link>}>
          <table className="grid-table w-full">
            <thead><tr><th>Symbol</th><th>Last</th><th>24h change</th><th className="text-right">Volume</th><th className="text-right">Bid</th><th className="text-right">Ask</th><th /></tr></thead>
            <tbody>
              {tickers?.map((t) => (
                <tr key={t.symbol} onClick={() => setSym(t.symbol)} className={`cursor-pointer ${t.symbol === sym ? "bg-panel-2" : ""}`}>
                  <td><div className="font-semibold">{t.symbol}</div><div className="text-[11px] text-dim">{t.name}</div></td>
                  <td className="num">{fmtCents(t.last_price)}</td>
                  <td><Change bps={t.change_bps} /></td>
                  <td className="num text-right">{fmtQty(t.volume_24h)}</td>
                  <td className="num text-right text-buy">{fmtCents(t.best_bid)}</td>
                  <td className="num text-right text-sell">{fmtCents(t.best_ask)}</td>
                  <td className="text-right"><Link to={`/trade/${t.symbol}`} className="text-xs text-accent" onClick={(e) => e.stopPropagation()}>Trade</Link></td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>
        <Panel title={`Order book · ${sym}`} bodyClass="py-2"><OrderBookView book={book} rows={7} /></Panel>
      </div>

      <div className="grid gap-4 xl:grid-cols-[1fr_1fr_340px]">
        <Panel title={`${sym} price · 1 minute candles`} right={<span className="text-xs text-dim">{candles ? `${fmtCompact(candles.reduce((a, c) => a + c.volume, 0))} shares in view` : ""}</span>}>
          <PriceChart candles={candles} height={220} />
        </Panel>
        <Panel title={`${sym} market depth`}><DepthChart book={book} height={290} /></Panel>
        <Panel title={`Recent trades · ${sym}`} bodyClass="py-2 overflow-auto max-h-[330px]"><TradesTape trades={trades} rows={20} /></Panel>
      </div>
    </div>
  );
}
