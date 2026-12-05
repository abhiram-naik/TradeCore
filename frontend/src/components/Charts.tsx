// Charts follow two rules: one y-axis per chart (price and volume are two
// stacked charts sharing the time axis, never a dual axis), and recessive
// grid/axes with a hover tooltip on every chart.
import {
  Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, ComposedChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import type { Book, Candle } from "../api/types";
import { fmtCents, fmtQty } from "../lib/money";
import { Empty } from "./ui";

const AXIS = { stroke: "#5d6678", fontSize: 11, tickLine: false, axisLine: false } as const;
const GRID = { stroke: "#222936", strokeDasharray: "0", vertical: false } as const;
const BUY = "#26a69a";
const SELL = "#ef5350";
const TT = {
  contentStyle: { background: "#161b24", border: "1px solid #222936", borderRadius: 6, fontSize: 12 },
  labelStyle: { color: "#8a93a6" },
  itemStyle: { color: "#e6e9ef" },
};
const hhmm = (t: number) => new Date(t * 1000).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });

interface CandleRow extends Candle { range: [number, number]; up: boolean }

// Custom candlestick: Recharts gives the pixel box of the [low, high] range bar;
// we draw the wick through it and the open/close body inside it.
function CandleShape(props: { x?: number; y?: number; width?: number; height?: number; payload?: CandleRow }) {
  const { x = 0, y = 0, width = 0, height = 0, payload } = props;
  if (!payload) return null;
  const { high, low, open, close, up } = payload;
  const span = Math.max(1, high - low);
  const py = (v: number) => y + ((high - v) / span) * height;
  const top = py(Math.max(open, close));
  const bot = py(Math.min(open, close));
  const color = up ? BUY : SELL;
  const cx = x + width / 2;
  const bw = Math.max(2, Math.min(10, width * 0.7));
  return (
    <g>
      <line x1={cx} x2={cx} y1={y} y2={y + height} stroke={color} strokeWidth={1} />
      <rect x={cx - bw / 2} y={top} width={bw} height={Math.max(1, bot - top)} fill={color} rx={1} />
    </g>
  );
}

export function PriceChart({ candles, height = 320 }: { candles: Candle[] | null; height?: number }) {
  if (!candles) return <div className="p-4 text-sm text-dim">Loading chart…</div>;
  if (!candles.length) return <Empty>No trades in this window yet</Empty>;
  const rows: CandleRow[] = candles.map((c) => ({ ...c, range: [c.low, c.high], up: c.close >= c.open }));
  const lo = Math.min(...candles.map((c) => c.low));
  const hi = Math.max(...candles.map((c) => c.high));
  const pad = Math.max(1, Math.round((hi - lo) * 0.08));
  return (
    <div className="flex h-full flex-col">
      <div style={{ height }}>
        <ResponsiveContainer width="100%" height="100%">
          <ComposedChart data={rows} margin={{ top: 8, right: 8, left: 0, bottom: 0 }} syncId="px">
            <CartesianGrid {...GRID} />
            <XAxis dataKey="time" tickFormatter={hhmm} {...AXIS} minTickGap={40} />
            <YAxis domain={[lo - pad, hi + pad]} tickFormatter={(v) => fmtCents(v)} {...AXIS} width={70} orientation="right" />
            <Tooltip {...TT} cursor={{ stroke: "#5d6678", strokeDasharray: "3 3" }}
              labelFormatter={(t) => hhmm(Number(t))}
              formatter={(_v, _n, item) => {
                const c = (item as { payload: CandleRow }).payload;
                return [`O ${fmtCents(c.open)}  H ${fmtCents(c.high)}  L ${fmtCents(c.low)}  C ${fmtCents(c.close)}`, "OHLC"];
              }} />
            <Bar dataKey="range" shape={<CandleShape />} isAnimationActive={false} />
          </ComposedChart>
        </ResponsiveContainer>
      </div>
      <div className="mt-1 h-[72px]">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={rows} margin={{ top: 0, right: 8, left: 0, bottom: 0 }} syncId="px">
            <XAxis dataKey="time" hide />
            <YAxis tickFormatter={(v) => fmtQty(v)} {...AXIS} width={70} orientation="right" tickCount={2} />
            <Tooltip {...TT} cursor={{ fill: "#ffffff08" }} labelFormatter={(t) => hhmm(Number(t))}
              formatter={(v) => [fmtQty(Number(v)), "Volume"]} />
            <Bar dataKey="volume" radius={[2, 2, 0, 0]} isAnimationActive={false}>
              {rows.map((r) => <Cell key={r.time} fill={r.up ? BUY : SELL} fillOpacity={0.45} />)}
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

/** Cumulative depth: how many shares are available up to each price. */
export function DepthChart({ book, height = 180 }: { book: Book | null; height?: number }) {
  if (!book || (!book.bids.length && !book.asks.length)) return <Empty>No resting orders</Empty>;
  let acc = 0;
  const bids = book.bids.map((l) => ({ price: l.price, bid: (acc += l.qty) })).reverse();
  acc = 0;
  const asks = book.asks.map((l) => ({ price: l.price, ask: (acc += l.qty) }));
  const data = [...bids, ...asks];
  return (
    <div style={{ height }} className="flex flex-col">
      <div className="flex gap-3 pb-1 pl-14 text-[11px] text-muted">
        <span className="flex items-center gap-1"><span className="h-2 w-3 rounded-sm bg-buy" />Bids (cumulative)</span>
        <span className="flex items-center gap-1"><span className="h-2 w-3 rounded-sm bg-sell" />Asks (cumulative)</span>
      </div>
      <div className="min-h-0 flex-1">
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={data} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
          <CartesianGrid {...GRID} />
          <XAxis dataKey="price" type="number" domain={["dataMin", "dataMax"]} tickFormatter={(v) => fmtCents(v)} {...AXIS} minTickGap={30} />
          <YAxis tickFormatter={(v) => fmtQty(v)} {...AXIS} width={56} />
          <Tooltip {...TT} labelFormatter={(p) => `Price ${fmtCents(Number(p))}`}
            formatter={(v, n) => [fmtQty(Number(v)), n === "bid" ? "Cumulative bids" : "Cumulative asks"]} />
          <Area type="stepAfter" dataKey="bid" stroke={BUY} strokeWidth={2} fill={BUY} fillOpacity={0.15} isAnimationActive={false} connectNulls={false} />
          <Area type="stepBefore" dataKey="ask" stroke={SELL} strokeWidth={2} fill={SELL} fillOpacity={0.15} isAnimationActive={false} connectNulls={false} />
        </AreaChart>
      </ResponsiveContainer>
      </div>
    </div>
  );
}
