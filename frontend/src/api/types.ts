export type Side = "BUY" | "SELL";
export type OrderType = "LIMIT" | "MARKET";
export type OrderStatus = "PENDING" | "OPEN" | "PARTIALLY_FILLED" | "FILLED" | "CANCELLED" | "REJECTED";

export interface User { id: number; username: string; created_at?: string }
export interface AuthResponse { user: User; access_token: string; token_type: string }

export interface Ticker {
  symbol: string; name: string; sector: string;
  last_price: number; open_24h: number; change: number; change_bps: number;
  high_24h: number | null; low_24h: number | null;
  volume_24h: number; notional_24h: number; trades_24h: number;
  best_bid: number | null; best_ask: number | null; spread: number | null; simulated: boolean;
}

export interface Level { price: number; qty: number; orders: number }
export interface Book {
  symbol: string; best_bid: number | null; best_ask: number | null; spread: number | null; mid: number | null;
  bids: Level[]; asks: Level[]; resting_orders: number; sequence: number;
}

export interface PublicTrade { id: number; symbol: string; price: number; qty: number; aggressor_side: Side; executed_at: string }
export interface Candle { time: number; open: number; high: number; low: number; close: number; volume: number }

export interface Order {
  id: number; symbol: string; client_order_id: string | null; side: Side; order_type: OrderType; tif: "GTC" | "IOC";
  limit_price: number | null; qty: number; filled_qty: number; remaining_qty: number; filled_notional: number;
  status: OrderStatus; reject_reason: string | null; created_at: string; updated_at: string;
}

export interface MyTrade { id: number; symbol: string; price: number; qty: number; side: Side; order_id: number; is_taker: boolean; notional: number; executed_at: string }

export interface Holding {
  symbol: string; name: string; qty: number; qty_available: number; qty_locked: number; cost_basis: number;
  last_price: number; market_value: number; unrealized_pnl: number; realized_pnl: number;
}
export interface Portfolio {
  cash_available: number; cash_locked: number; cash_total: number; holdings: Holding[];
  market_value: number; cost_basis: number; unrealized_pnl: number; realized_pnl: number; total_value: number;
}
export interface Account { user: User; cash_available: number; cash_locked: number; cash_total: number; updated_at: string }
export interface LedgerEntry {
  id: number; kind: string; symbol: string | null; cash_delta: number; locked_delta: number; qty_delta: number;
  cash_after: number; order_id: number | null; trade_id: number | null; note: string | null; created_at: string;
}
export interface Audit { ok: boolean; checks: Record<string, { ok: boolean; violations: unknown[] }> }
