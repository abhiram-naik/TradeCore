import { useNavigate } from "react-router-dom";
import { Change, Panel, SimBadge } from "../components/ui";
import { useTickers } from "../hooks/data";
import { fmtCents, fmtMoney, fmtQty } from "../lib/money";

export function Markets() {
  const tickers = useTickers();
  const nav = useNavigate();
  return (
    <div className="mx-auto max-w-[1400px]">
      <Panel title={<span className="flex items-center gap-2">Market overview <SimBadge /></span>} bodyClass="p-0 overflow-x-auto"
        right={<span className="text-xs text-dim">Updates every second over WebSocket</span>}>
        <table className="grid-table w-full">
          <thead>
            <tr>
              <th>Symbol</th><th>Sector</th><th className="text-right">Last</th><th className="text-right">Change</th>
              <th className="text-right">24h high</th><th className="text-right">24h low</th><th className="text-right">Volume</th>
              <th className="text-right">Turnover</th><th className="text-right">Bid</th><th className="text-right">Ask</th><th className="text-right">Spread</th>
            </tr>
          </thead>
          <tbody>
            {tickers?.map((t) => (
              <tr key={t.symbol} className="cursor-pointer" onClick={() => nav(`/trade/${t.symbol}`)}>
                <td><div className="font-semibold">{t.symbol}</div><div className="text-[11px] text-dim">{t.name}</div></td>
                <td className="text-muted">{t.sector}</td>
                <td className="num text-right">{fmtCents(t.last_price)}</td>
                <td className="text-right"><Change bps={t.change_bps} /><div className="text-[11px]"><Change cents={t.change} /></div></td>
                <td className="num text-right">{fmtCents(t.high_24h)}</td>
                <td className="num text-right">{fmtCents(t.low_24h)}</td>
                <td className="num text-right">{fmtQty(t.volume_24h)}</td>
                <td className="num text-right">{fmtMoney(t.notional_24h)}</td>
                <td className="num text-right text-buy">{fmtCents(t.best_bid)}</td>
                <td className="num text-right text-sell">{fmtCents(t.best_ask)}</td>
                <td className="num text-right">{fmtCents(t.spread)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Panel>
      <p className="mt-3 text-xs text-dim">All six companies are fictional. Prices are formed by simulated market-maker and trader bots whose orders go through the same matching engine as yours.</p>
    </div>
  );
}
