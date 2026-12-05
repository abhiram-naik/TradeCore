"""Simulated market participants.

Three bot accounts trade through exactly the same OrderService path as human
users (reserve -> C++ match -> settle), so every price on the charts comes from
a real execution in the matching engine, not from a random-number generator
drawn straight onto the screen.

  mm_bot     market maker: keeps a 5-level ladder of bids and asks around a
             hidden "fair value" and skews its quotes against its inventory.
  flow_bot   liquidity taker: market and marketable-limit orders, leaning
             toward the fair value (so prices drift with it).
  limit_bot  passive trader: GTC limit orders near the mid that rest, add
             depth, and are cancelled after 30-90 s if not filled.

The hidden fair value follows a mean-reverting random walk (Ornstein-
Uhlenbeck around the instrument's reference price). Floats are used only for
that random walk; every order price is rounded to integer cents before it
reaches the engine. All tickers and companies are fictional.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import time
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.errors import AppError
from app.core.logging import log
from app.services.accounts import AccountService
from app.services.market import MarketData
from app.services.orders import OrderService, PlaceRequest

logger = logging.getLogger("tradecore.sim")

BOTS = {
    # name: (cash cents, shares per symbol)
    "mm_bot": (5_000_000_000, 400_000),
    "flow_bot": (2_000_000_000, 150_000),
    "limit_bot": (2_000_000_000, 150_000),
}
LEVELS = 5


class MarketSimulator:
    def __init__(self, db: AsyncEngine, orders: OrderService, market: MarketData, *, tick: float,
                 seed: int | None = None, retention_hours: int = 72) -> None:
        self.db = db
        self.orders = orders
        self.market = market
        self.tick = tick
        self.rng = random.Random(seed)
        self.retention_hours = retention_hours
        self.bot_ids: dict[str, int] = {}
        self.fair: dict[str, float] = {}
        self.mm_quotes: dict[str, dict[int, tuple[str, int]]] = {}  # symbol -> order_id -> (side, price)
        self.passive: dict[str, list[tuple[int, float]]] = {}       # symbol -> [(order_id, expiry)]
        self._seq = 0
        self.running = False

    # ------------------------------------------------------------ setup
    async def ensure_bots(self) -> None:
        symbols = list(self.market.instruments)
        async with self.db.begin() as conn:
            for name, (cash, shares) in BOTS.items():
                row = (await conn.execute(text("SELECT id FROM users WHERE username = :n"), {"n": name})).first()
                if row is None:
                    user = await AccountService.create_user(conn, name, "!bot-account-no-login", cash=cash,
                                                            is_bot=True)
                    uid = user["id"]
                else:
                    uid = row.id
                self.bot_ids[name] = uid
                for s in symbols:
                    inserted = (await conn.execute(text(
                        "INSERT INTO positions (user_id, symbol, qty_available) VALUES (:u, :s, :q) "
                        "ON CONFLICT DO NOTHING RETURNING user_id"), {"u": uid, "s": s, "q": shares})).first()
                    if inserted:
                        # Shares are granted at the reference price so P&L is meaningful.
                        ref = self.market.instruments[s]["reference_price"]
                        await conn.execute(
                            text("UPDATE positions SET cost_basis = :c WHERE user_id = :u AND symbol = :s"),
                            {"c": ref * shares, "u": uid, "s": s})
                        bal = (await conn.execute(text("SELECT cash_available FROM accounts WHERE user_id = :u"),
                                                  {"u": uid})).scalar_one()
                        await conn.execute(text(
                            "INSERT INTO ledger_entries (user_id, kind, symbol, qty_delta, cash_after, note) "
                            "VALUES (:u, 'SHARE_GRANT', :s, :q, :c, 'Simulator inventory')"),
                            {"u": uid, "s": s, "q": shares, "c": bal})
            # Re-attach to bot orders that survived a restart.
            rows = (await conn.execute(text(
                "SELECT id, user_id, symbol, side, limit_price FROM orders WHERE user_id = ANY(:u) "
                "AND status IN ('OPEN', 'PARTIALLY_FILLED')"), {"u": list(self.bot_ids.values())})).all()
        now = time.monotonic()
        for s in symbols:
            self.fair[s] = float(self.market.last_price.get(s, self.market.instruments[s]["reference_price"]))
            self.mm_quotes[s] = {}
            self.passive[s] = []
        for r in rows:
            if r.user_id == self.bot_ids["mm_bot"]:
                self.mm_quotes[r.symbol][r.id] = (r.side, r.limit_price)
            elif r.user_id == self.bot_ids["limit_bot"]:
                self.passive[r.symbol].append((r.id, now + self.rng.uniform(5, 60)))

    # ------------------------------------------------------------ loop
    async def run(self) -> None:
        self.running = True
        last_prune = 0.0
        while self.running:
            started = time.monotonic()
            for symbol in list(self.market.instruments):
                try:
                    await self.step(symbol)
                except Exception as exc:  # never let one bad step kill the market
                    log(logger, logging.WARNING, "simulator step failed", symbol=symbol, error=repr(exc))
            if time.monotonic() - last_prune > 3600:
                last_prune = time.monotonic()
                try:
                    await self.prune()
                except Exception as exc:
                    log(logger, logging.WARNING, "prune failed", error=repr(exc))
            await asyncio.sleep(max(0.05, self.tick - (time.monotonic() - started)))

    def stop(self) -> None:
        self.running = False

    async def step(self, symbol: str) -> None:
        ref = self.market.instruments[symbol]["reference_price"]
        fv = self.fair[symbol]
        # Ornstein-Uhlenbeck step around the reference price.
        fv += 0.003 * (ref - fv) + 0.0018 * fv * self.rng.gauss(0, 1)
        fv = min(max(fv, ref * 0.4), ref * 2.5)
        self.fair[symbol] = fv
        await self._market_maker(symbol, fv)
        await self._flow(symbol, fv)
        await self._passive(symbol, fv)

    def _coid(self, bot: str) -> str:
        self._seq += 1
        return f"{bot}-{int(time.time() * 1000)}-{self._seq}"

    async def _place(self, bot: str, **kw: Any) -> dict[str, Any] | None:
        try:
            order, _ = await self.orders.place(self.bot_ids[bot], PlaceRequest(client_order_id=self._coid(bot), **kw))
            return order
        except AppError as exc:
            log(logger, logging.DEBUG, "bot order rejected", bot=bot, code=exc.code)
            return None

    async def _cancel(self, bot: str, order_id: int) -> None:
        with contextlib.suppress(AppError):
            await self.orders.cancel(self.bot_ids[bot], order_id)

    async def _market_maker(self, symbol: str, fv: float) -> None:
        step = max(1, round(fv * 0.0006))
        half_spread = max(1, round(fv * 0.0008))
        center = round(fv)
        want: dict[tuple[str, int], int] = {}
        for i in range(LEVELS):
            want[("BUY", center - half_spread - i * step)] = 1
            want[("SELL", center + half_spread + i * step)] = 1
        quotes = self.mm_quotes[symbol]
        live = await self._live_ids(list(quotes))
        for oid in list(quotes):
            if oid not in live:
                quotes.pop(oid)
        have = {v: k for k, v in quotes.items()}
        for key, oid in have.items():
            if key not in want:
                await self._cancel("mm_bot", oid)
                quotes.pop(oid, None)
        for side, price in want:
            if (side, price) in have or price <= 0:
                continue
            qty = self.rng.randint(20, 160) * (1 + abs(price - center) // max(1, step) // 2)
            o = await self._place("mm_bot", symbol=symbol, side=side, order_type="LIMIT", price=price, qty=qty)
            if o and o["status"] in ("OPEN", "PARTIALLY_FILLED"):
                quotes[o["id"]] = (side, price)

    async def _flow(self, symbol: str, fv: float) -> None:
        if self.rng.random() > 0.55:
            return
        book = self.orders.gw.book(symbol, 1)
        mid = book.mid or round(fv)
        lean = max(-0.3, min(0.3, (fv - mid) / mid * 80))
        side = "BUY" if self.rng.random() < 0.5 + lean else "SELL"
        qty = max(1, int(self.rng.expovariate(1 / 25)))
        if self.rng.random() < 0.6:
            await self._place("flow_bot", symbol=symbol, side=side, order_type="MARKET", qty=qty)
        else:
            touch = book.best_ask if side == "BUY" else book.best_bid
            if touch:
                await self._place("flow_bot", symbol=symbol, side=side, order_type="LIMIT", price=touch, qty=qty,
                                  tif="IOC")

    async def _passive(self, symbol: str, fv: float) -> None:
        now = time.monotonic()
        keep = []
        for oid, expiry in self.passive[symbol]:
            if now >= expiry:
                await self._cancel("limit_bot", oid)
            else:
                keep.append((oid, expiry))
        self.passive[symbol] = keep
        if self.rng.random() > 0.35 or len(keep) > 12:
            return
        side = "BUY" if self.rng.random() < 0.5 else "SELL"
        off = abs(self.rng.gauss(0, fv * 0.003))
        price = round(fv - off) if side == "BUY" else round(fv + off)
        qty = self.rng.randint(5, 120)
        o = await self._place("limit_bot", symbol=symbol, side=side, order_type="LIMIT", price=max(1, price), qty=qty)
        if o and o["status"] in ("OPEN", "PARTIALLY_FILLED"):
            self.passive[symbol].append((o["id"], now + self.rng.uniform(30, 90)))

    async def _live_ids(self, ids: list[int]) -> set[int]:
        if not ids:
            return set()
        async with self.db.connect() as conn:
            rows = (await conn.execute(text(
                "SELECT id FROM orders WHERE id = ANY(:ids) AND status IN ('OPEN', 'PARTIALLY_FILLED')"),
                {"ids": ids})).all()
        return {r.id for r in rows}

    async def prune(self) -> dict[str, int]:
        """Delete bot-vs-bot history older than the retention window so the free
        Postgres tier does not fill up. Human trades and orders are never pruned."""
        cutoff = {"h": self.retention_hours}
        async with self.db.begin() as conn:
            led = (await conn.execute(text(
                "DELETE FROM ledger_entries l USING users u WHERE l.user_id = u.id AND u.is_bot "
                "AND l.kind NOT IN ('DEPOSIT', 'SHARE_GRANT') AND l.created_at < now() - make_interval(hours => :h)"),
                cutoff)).rowcount
            trd = (await conn.execute(text(
                "DELETE FROM trades WHERE NOT involves_human AND executed_at < now() - make_interval(hours => :h)"),
                cutoff)).rowcount
            ords = (await conn.execute(text(
                "DELETE FROM orders o USING users u WHERE o.user_id = u.id AND u.is_bot "
                "AND o.status IN ('FILLED', 'CANCELLED', 'REJECTED') "
                "AND o.updated_at < now() - make_interval(hours => :h) "
                "AND NOT EXISTS (SELECT 1 FROM trades t WHERE t.buy_order_id = o.id) "
                "AND NOT EXISTS (SELECT 1 FROM trades t WHERE t.sell_order_id = o.id)"), cutoff)).rowcount
        out = {"ledger": led, "trades": trd, "orders": ords}
        log(logger, logging.INFO, "pruned bot history", **out)
        return out


