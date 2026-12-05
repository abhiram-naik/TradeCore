"""Market data read models: instruments, tickers, public trades, candles."""

from __future__ import annotations

import time
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.services.engine_gateway import EngineGateway

INTERVALS = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600}


class MarketData:
    def __init__(self, db: AsyncEngine, gw: EngineGateway) -> None:
        self.db = db
        self.gw = gw
        self.instruments: dict[str, dict[str, Any]] = {}
        self.last_price: dict[str, int] = {}
        self._stats: dict[str, dict[str, Any]] = {}
        self._stats_at = 0.0

    async def load(self) -> None:
        async with self.db.connect() as conn:
            rows = (await conn.execute(text(
                "SELECT symbol, name, sector, reference_price FROM instruments WHERE is_active ORDER BY symbol"))).all()
            self.instruments = {r.symbol: dict(r._mapping) for r in rows}
            last = (await conn.execute(text(
                "SELECT DISTINCT ON (symbol) symbol, price FROM trades ORDER BY symbol, executed_at DESC, id DESC"
            ))).all()
        self.last_price = {r.symbol: r.price for r in last}

    def on_trades(self, symbol: str, trades: list[dict[str, Any]]) -> None:
        if trades:
            self.last_price[symbol] = trades[-1]["price"]

    async def refresh_stats(self, max_age: float = 2.0) -> None:
        if time.monotonic() - self._stats_at < max_age:
            return
        async with self.db.connect() as conn:
            rows = (await conn.execute(text(
                """
                SELECT symbol,
                       (array_agg(price ORDER BY executed_at, id))[1] AS open_24h,
                       MAX(price) AS high_24h, MIN(price) AS low_24h,
                       SUM(qty) AS volume_24h, SUM(price * qty) AS notional_24h, COUNT(*) AS trades_24h
                FROM trades WHERE executed_at > now() - interval '24 hours'
                GROUP BY symbol
                """))).all()
        self._stats = {r.symbol: dict(r._mapping) for r in rows}
        self._stats_at = time.monotonic()

    def ticker(self, symbol: str) -> dict[str, Any]:
        inst = self.instruments[symbol]
        st = self._stats.get(symbol, {})
        book = self.gw.book(symbol, 1)
        last = self.last_price.get(symbol, inst["reference_price"])
        open_ = st.get("open_24h") or inst["reference_price"]
        return {
            "symbol": symbol,
            "name": inst["name"],
            "sector": inst["sector"],
            "last_price": last,
            "open_24h": open_,
            "change": last - open_,
            "change_bps": (last - open_) * 10_000 // open_ if open_ else 0,
            "high_24h": st.get("high_24h"),
            "low_24h": st.get("low_24h"),
            "volume_24h": int(st.get("volume_24h") or 0),
            "notional_24h": int(st.get("notional_24h") or 0),
            "trades_24h": int(st.get("trades_24h") or 0),
            "best_bid": book.best_bid,
            "best_ask": book.best_ask,
            "spread": book.spread,
            "simulated": True,
        }

    def tickers(self) -> list[dict[str, Any]]:
        return [self.ticker(s) for s in self.instruments]

    def book(self, symbol: str, depth: int) -> dict[str, Any]:
        b = self.gw.book(symbol, depth)
        return {
            "symbol": symbol,
            "best_bid": b.best_bid,
            "best_ask": b.best_ask,
            "spread": b.spread,
            "mid": b.mid,
            "bids": [{"price": lv.price, "qty": lv.qty, "orders": lv.orders} for lv in b.bids],
            "asks": [{"price": lv.price, "qty": lv.qty, "orders": lv.orders} for lv in b.asks],
            "resting_orders": b.order_count,
            "sequence": b.sequence,
        }

    async def recent_trades(self, symbol: str, limit: int) -> list[dict[str, Any]]:
        async with self.db.connect() as conn:
            rows = (await conn.execute(text(
                "SELECT id, price, qty, aggressor_side, executed_at FROM trades WHERE symbol = :s "
                "ORDER BY executed_at DESC, id DESC LIMIT :l"), {"s": symbol, "l": limit})).all()
        return [{"id": r.id, "symbol": symbol, "price": r.price, "qty": r.qty, "aggressor_side": r.aggressor_side,
                 "executed_at": r.executed_at.isoformat()} for r in rows]

    async def candles(self, symbol: str, interval: str, limit: int) -> list[dict[str, Any]]:
        secs = INTERVALS[interval]
        async with self.db.connect() as conn:
            rows = (await conn.execute(text(
                """
                SELECT date_bin(make_interval(secs => :secs), executed_at, TIMESTAMPTZ '2000-01-01') AS bucket,
                       (array_agg(price ORDER BY executed_at, id))[1] AS open,
                       MAX(price) AS high, MIN(price) AS low,
                       (array_agg(price ORDER BY executed_at DESC, id DESC))[1] AS close,
                       SUM(qty) AS volume
                FROM trades
                WHERE symbol = :s AND executed_at > now() - make_interval(secs => :span)
                GROUP BY bucket ORDER BY bucket
                """), {"secs": secs, "s": symbol, "span": secs * limit})).all()
        return [{"time": int(r.bucket.timestamp()), "open": r.open, "high": r.high, "low": r.low, "close": r.close,
                 "volume": int(r.volume)} for r in rows]
