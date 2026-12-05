import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api/client";
import type { Candle, MyTrade, Order, Portfolio } from "../api/types";
import { DepthChart, PriceChart } from "../components/Charts";
import { OrderBookView } from "../components/OrderBook";
import { OrderForm } from "../components/OrderForm";
import { TradesTape } from "../components/TradesTape";
import { Change, Empty, Panel, SideTag, SimBadge, StatusTag } from "../components/ui";
import { useAuth } from "../hooks/auth";
import { useBook, useFetch, useMarketTrades, useTickers } from "../hooks/data";
import { fmtCents, fmtQty, fmtTime } from "../lib/money";

const INTERVALS = ["1m", "5m", "15m"] as const;

export function Trade() {
  const { symbol = "NOVR" } = useParams();
  const sym = symbol.toUpperCase();
  const { userVersion, bump } = useAuth();
  const tickers = useTickers();
  const t = tickers?.find((x) => x.symbol === sym);
  const [interval, setInterval_] = useState<(typeof INTERVALS)[number]>("1m");
  const [picked, setPicked] = useState<number | null>(null);
  const [tab, setTab] = useState<"open" | "fills">("open");
  const book = useBook(sym, 15);
  const trades = useMarketTrades(sym, 40);
  const { data: candles } = useFetch<Candle[]>(`/api/instruments/${sym}/candles?interval=${interval}&limit=120`, [sym, interval, userVersion], 10_000);
  const { data: pf } = useFetch<Portfolio>("/api/portfolio", [userVersion]);
  const { data: open } = useFetch<Order[]>(`/api/orders?status=open&symbol=${sym}`, [sym, userVersion]);
  const { data: fills } = useFetch<MyTrade[]>(`/api/trades/me?symbol=${sym}&limit=50`, [sym, userVersion]);

  if (tickers && !t) return <Empty>Unknown symbol {sym}. <Link className="text-accent" to="/markets">Back to markets</Link></Empty>;

  return (
    <div className="mx-auto flex max-w-[1700px] flex-col gap-3">
      <div className="panel flex flex-wrap items-center gap-x-8 gap-y-2 px-4 py-3">
        <div>
          <div className="flex items-center gap-2"><span className="text-xl font-bold">{sym}</span><SimBadge /></div>
          <div className="text-xs text-dim">{t?.name} · {t?.sector}</div>
        </div>
        <div><div className="num text-2xl font-semibold">{fmtCents(t?.last_price)}</div><Change bps={t?.change_bps ?? 0} className="text-xs" /></div>
        {[["24h high", fmtCents(t?.high_24h)], ["24h low", fmtCents(t?.low_24h)], ["24h volume", fmtQty(t?.volume_24h)],
          ["Best bid", fmtCents(t?.best_bid)], ["Best ask", fmtCents(t?.best_ask)], ["Spread", fmtCents(t?.spread)]].map(([k, v]) => (
          <div key={k}><div className="text-[11px] text-dim">{k}</div><div className="num text-sm">{v}</div></div>
        ))}
        <div className="ml-auto flex gap-1">
          {tickers?.map((x) => (
            <Link key={x.symbol} to={`/trade/${x.symbol}`} className={`tab ${x.symbol === sym ? "tab-active" : ""}`}>{x.symbol}</Link>
          ))}
        </div>
      </div>

      <div className="grid gap-3 xl:grid-cols-[1fr_300px_300px]">
        <div className="flex min-w-0 flex-col gap-3">
          <Panel title="Price" right={
            <div className="flex gap-1">{INTERVALS.map((i) => <button key={i} className={`tab ${interval === i ? "tab-active" : ""}`} onClick={() => setInterval_(i)}>{i}</button>)}</div>}>
            <PriceChart candles={candles} height={300} />
          </Panel>
          <Panel title="Market depth"><DepthChart book={book} height={170} /></Panel>
        </div>
        <Panel title="Order book" bodyClass="py-2" right={<span className="text-[11px] text-dim">click a price to use it</span>}>
          <OrderBookView book={book} rows={12} onPick={setPicked} />
        </Panel>
        <div className="flex flex-col gap-3">
          <Panel title="Place order"><OrderForm symbol={sym} book={book} portfolio={pf} pickedPrice={picked} /></Panel>
          <Panel title="Trade tape" bodyClass="py-2 max-h-[330px] overflow-auto"><TradesTape trades={trades} rows={40} /></Panel>
        </div>
      </div>

      <Panel bodyClass="p-0 overflow-x-auto" title={
        <span className="flex gap-1 normal-case tracking-normal">
          <button className={`tab ${tab === "open" ? "tab-active" : ""}`} onClick={() => setTab("open")}>Open orders ({open?.length ?? 0})</button>
          <button className={`tab ${tab === "fills" ? "tab-active" : ""}`} onClick={() => setTab("fills")}>My fills</button>
        </span>}>
        {tab === "open" ? (
          open && open.length ? (
            <table className="grid-table w-full">
              <thead><tr><th>Time</th><th>Side</th><th>Type</th><th className="text-right">Price</th><th className="text-right">Qty</th><th className="text-right">Filled</th><th>Status</th><th /></tr></thead>
              <tbody>
                {open.map((o) => (
                  <tr key={o.id}>
                    <td className="num text-muted">{fmtTime(o.created_at)}</td><td><SideTag side={o.side} /></td><td>{o.order_type} {o.tif}</td>
                    <td className="num text-right">{fmtCents(o.limit_price)}</td><td className="num text-right">{fmtQty(o.qty)}</td>
                    <td className="num text-right">{fmtQty(o.filled_qty)}</td><td><StatusTag status={o.status} /></td>
                    <td className="text-right"><button className="btn-ghost text-xs text-sell" onClick={async () => { await api(`/api/orders/${o.id}`, { method: "DELETE" }); bump(); }}>Cancel</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : <Empty>No open orders for {sym}</Empty>
        ) : fills && fills.length ? (
          <table className="grid-table w-full">
            <thead><tr><th>Time</th><th>Side</th><th className="text-right">Price</th><th className="text-right">Qty</th><th className="text-right">Notional</th><th>Role</th></tr></thead>
            <tbody>
              {fills.map((f) => (
                <tr key={`${f.id}-${f.side}`}>
                  <td className="num text-muted">{fmtTime(f.executed_at)}</td><td><SideTag side={f.side} /></td>
                  <td className="num text-right">{fmtCents(f.price)}</td><td className="num text-right">{fmtQty(f.qty)}</td>
                  <td className="num text-right">{fmtCents(f.notional)}</td><td className="text-muted">{f.is_taker ? "Taker" : "Maker"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : <Empty>No fills in {sym} yet</Empty>}
      </Panel>
    </div>
  );
}
