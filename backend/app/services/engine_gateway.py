"""Thin wrapper around the C++ `tradecore_engine` module.

Python never matches orders: it only translates between API/DB vocabulary
(strings, rows) and the engine's enums, and keeps one asyncio.Lock per
symbol so that (reserve -> match -> settle) for one symbol happens in exactly
the order the engine saw the orders.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

import tradecore_engine as te

SIDE = {"BUY": te.Side.BUY, "SELL": te.Side.SELL}
OTYPE = {"LIMIT": te.OrderType.LIMIT, "MARKET": te.OrderType.MARKET}
TIF = {"GTC": te.TimeInForce.GTC, "IOC": te.TimeInForce.IOC}
STATUS = {
    te.OrderStatus.NEW: "OPEN",
    te.OrderStatus.PARTIALLY_FILLED: "PARTIALLY_FILLED",
    te.OrderStatus.FILLED: "FILLED",
    te.OrderStatus.CANCELLED: "CANCELLED",
    te.OrderStatus.REJECTED: "REJECTED",
}
MAX_PRICE: int = te.MAX_PRICE
MAX_QTY: int = te.MAX_QTY


@dataclass(frozen=True)
class Level:
    price: int
    qty: int
    orders: int


@dataclass(frozen=True)
class Book:
    symbol: str
    best_bid: int | None
    best_ask: int | None
    bids: list[Level]
    asks: list[Level]
    order_count: int
    sequence: int

    @property
    def spread(self) -> int | None:
        if self.best_bid is None or self.best_ask is None:
            return None
        return self.best_ask - self.best_bid

    @property
    def mid(self) -> int | None:
        if self.best_bid is None or self.best_ask is None:
            return None
        return (self.best_bid + self.best_ask) // 2


class EngineGateway:
    def __init__(self, symbols: list[str]) -> None:
        self.ex = te.Exchange()
        self.locks: dict[str, asyncio.Lock] = {}
        for s in symbols:
            self.add_symbol(s)

    def add_symbol(self, symbol: str) -> None:
        self.ex.add_symbol(symbol)
        self.locks.setdefault(symbol, asyncio.Lock())

    def has(self, symbol: str) -> bool:
        return self.ex.has_symbol(symbol)

    def submit(self, symbol: str, order_id: int, user_id: int, side: str, order_type: str, price: int, qty: int,
               tif: str) -> te.ExecutionReport:
        return self.ex.submit(symbol, order_id, user_id, SIDE[side], OTYPE[order_type], price, qty, TIF[tif])

    def cancel(self, symbol: str, order_id: int) -> te.CancelResult:
        return self.ex.cancel(symbol, order_id)

    def restore(self, symbol: str, order_id: int, user_id: int, side: str, price: int, remaining: int,
                original: int) -> te.ExecutionReport:
        return self.ex.restore(symbol, order_id, user_id, SIDE[side], price, remaining, original)

    def reset(self, symbol: str) -> None:
        self.ex.reset_symbol(symbol)

    def book(self, symbol: str, levels: int = 10) -> Book:
        s = self.ex.snapshot(symbol, levels)
        return Book(
            symbol=symbol,
            best_bid=s.best_bid,
            best_ask=s.best_ask,
            bids=[Level(lv.price, lv.qty, lv.orders) for lv in s.bids],
            asks=[Level(lv.price, lv.qty, lv.orders) for lv in s.asks],
            order_count=s.order_count,
            sequence=s.sequence,
        )

    def resting(self, symbol: str) -> dict[int, int]:
        """order id -> remaining qty for every resting order of `symbol`."""
        return {o.id: o.remaining_qty for o in self.ex.orders(symbol)}

    def invariants_ok(self, symbol: str) -> bool:
        return self.ex.check_invariants(symbol)

    def set_next_trade_id(self, next_id: int) -> None:
        self.ex.set_next_trade_id(next_id)
