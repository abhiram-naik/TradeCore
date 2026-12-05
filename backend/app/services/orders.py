"""Order lifecycle: reserve -> match (C++) -> settle, plus cancel and recovery.

Consistency design
------------------
Every order for symbol S runs inside `gateway.locks[S]` (one asyncio.Lock per
symbol), so the database sees S's orders in exactly the order the engine
matched them. Orders for different symbols proceed concurrently.

  1. Transaction A  (reserve)
       lock the user's account row (and position row for sells), check funds,
       move cash/shares from available to locked, insert the order as PENDING.
  2. Engine         (match, C++)
       pure in-memory price-time matching; returns fills.
  3. Transaction B  (settle)
       lock every involved account, position and order row (always in the
       order accounts -> positions -> orders, each sorted by key, so two
       settlements can never deadlock), insert trades (engine_trade_id is
       UNIQUE, so the same execution can never be settled twice), move cash
       and shares, update order statuses, write ledger entries.

If B fails after retries, the engine has already changed but the database
has not. The symbol is halted, its book is rebuilt from the database (the
source of truth) and the PENDING order is rejected and its reservation
released. On startup the same recovery runs for every symbol.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.errors import AppError, Conflict, NotFound, ServiceUnavailable, Unprocessable
from app.core.logging import log
from app.services.engine_gateway import MAX_PRICE, MAX_QTY, STATUS, EngineGateway

logger = logging.getLogger("tradecore.orders")

LIVE = ("PENDING", "OPEN", "PARTIALLY_FILLED")
RESTING = ("OPEN", "PARTIALLY_FILLED")

ORDER_COLUMNS = """id, user_id, symbol, client_order_id, side, order_type, tif, limit_price, reserve_price, qty,
    filled_qty, filled_notional, reserved_cash, status, reject_reason, created_at, updated_at"""


def order_out(row: Any) -> dict[str, Any]:
    m = dict(row._mapping) if hasattr(row, "_mapping") else dict(row)
    live = m["status"] in RESTING
    return {
        "id": m["id"],
        "symbol": m["symbol"],
        "client_order_id": m["client_order_id"],
        "side": m["side"],
        "order_type": m["order_type"],
        "tif": m["tif"],
        "limit_price": m["limit_price"],
        "qty": m["qty"],
        "filled_qty": m["filled_qty"],
        "remaining_qty": m["qty"] - m["filled_qty"] if live else 0,
        "filled_notional": m["filled_notional"],
        "status": m["status"],
        "reject_reason": m["reject_reason"],
        "created_at": m["created_at"].isoformat(),
        "updated_at": m["updated_at"].isoformat(),
    }


@dataclass
class PlaceRequest:
    symbol: str
    side: str           # BUY | SELL
    order_type: str     # LIMIT | MARKET
    qty: int
    price: int | None = None  # cents, LIMIT only
    tif: str = "GTC"
    client_order_id: str | None = None


@dataclass
class SettlementResult:
    trades: list[dict[str, Any]] = field(default_factory=list)
    touched_orders: set[int] = field(default_factory=set)
    fills: list[tuple[int, dict[str, Any]]] = field(default_factory=list)  # (user_id, fill)


class OrderService:
    def __init__(self, db: AsyncEngine, gateway: EngineGateway, *, protection_bps: int = 500,
                 on_settled=None) -> None:
        self.db = db
        self.gw = gateway
        self.protection_bps = protection_bps
        self.halted: set[str] = set()
        self.on_settled = on_settled  # async callback(symbol, SettlementResult, order_ids)
        # Test hook: called inside transaction B before commit (failure injection).
        self.before_settle_commit = None
        self.settle_retries = 3

    # ------------------------------------------------------------------ place

    async def place(self, user_id: int, req: PlaceRequest) -> tuple[dict[str, Any], bool]:
        """Returns (order, replayed). `replayed` is True for an idempotent retry."""
        self._validate(req)
        if req.client_order_id:
            existing = await self._find_by_client_id(user_id, req.client_order_id)
            if existing is not None:
                return order_out(existing), True

        lock = self.gw.locks[req.symbol]
        async with lock:
            if req.symbol in self.halted:
                raise ServiceUnavailable(f"{req.symbol} is temporarily halted while its book is re-synchronised",
                                         code="SYMBOL_HALTED")
            reserve_price = self._reserve_price(req)

            # ---- Transaction A: reserve funds and record the order as PENDING
            try:
                async with self.db.begin() as conn:
                    order_id = await self._reserve(conn, user_id, req, reserve_price)
            except IntegrityError as exc:
                if req.client_order_id and "ux_orders_user_client_id" in str(exc.orig):
                    existing = await self._find_by_client_id(user_id, req.client_order_id)
                    if existing is not None:
                        return order_out(existing), True
                raise

            # ---- Engine: price-time matching in C++
            engine_price = req.price if req.order_type == "LIMIT" else reserve_price
            rep = self.gw.submit(req.symbol, order_id, user_id, req.side, req.order_type, engine_price, req.qty,
                                 req.tif)

            # ---- Transaction B: settle
            try:
                result = await self._settle_with_retry(req.symbol, order_id, rep)
            except Exception as exc:
                log(logger, logging.ERROR, "settlement failed; re-synchronising symbol", symbol=req.symbol,
                    order_id=order_id, error=repr(exc))
                await self._resync(req.symbol, failed_order_id=order_id)
                raise ServiceUnavailable("Order could not be settled and was rolled back; please retry",
                                         code="SETTLEMENT_FAILED") from exc

        order = await self.get(user_id, order_id)
        if self.on_settled is not None:
            await self.on_settled(req.symbol, result)
        return order, False

    def _validate(self, req: PlaceRequest) -> None:
        if not self.gw.has(req.symbol):
            raise NotFound(f"Unknown symbol {req.symbol}", code="UNKNOWN_SYMBOL")
        if req.side not in ("BUY", "SELL"):
            raise Unprocessable("side must be BUY or SELL", code="INVALID_SIDE")
        if not 1 <= req.qty <= MAX_QTY:
            raise Unprocessable(f"qty must be between 1 and {MAX_QTY}", code="INVALID_QUANTITY")
        if req.order_type == "LIMIT":
            if req.price is None or not 1 <= req.price <= MAX_PRICE:
                raise Unprocessable("LIMIT orders need price_cents between 1 and "
                                    f"{MAX_PRICE}", code="INVALID_PRICE")
            if req.tif not in ("GTC", "IOC"):
                raise Unprocessable("tif must be GTC or IOC", code="INVALID_TIF")
        elif req.order_type == "MARKET":
            if req.price is not None:
                raise Unprocessable("MARKET orders must not carry a price", code="INVALID_PRICE")
            req.tif = "IOC"
        else:
            raise Unprocessable("order_type must be LIMIT or MARKET", code="INVALID_ORDER_TYPE")

    def _reserve_price(self, req: PlaceRequest) -> int:
        """Per-share price used to reserve cash (buys) and, for market orders, the
        protection bound the engine will not trade beyond."""
        if req.order_type == "LIMIT":
            assert req.price is not None
            return req.price
        book = self.gw.book(req.symbol, 1)
        bps = self.protection_bps
        if req.side == "BUY":
            if book.best_ask is None:
                raise Unprocessable("No sell orders on the book for a market buy", code="NO_LIQUIDITY")
            return min(MAX_PRICE, -(-book.best_ask * (10_000 + bps) // 10_000))  # ceil
        if book.best_bid is None:
            raise Unprocessable("No buy orders on the book for a market sell", code="NO_LIQUIDITY")
        return max(1, book.best_bid * (10_000 - bps) // 10_000)  # floor

    async def _reserve(self, conn: AsyncConnection, user_id: int, req: PlaceRequest, reserve_price: int) -> int:
        acct = (await conn.execute(text(
            "SELECT cash_available, cash_locked FROM accounts WHERE user_id = :u FOR UPDATE"), {"u": user_id})).one()
        reserved_cash = 0
        if req.side == "BUY":
            need = reserve_price * req.qty
            if acct.cash_available < need:
                raise Unprocessable(
                    f"Insufficient funds: order needs {need} cents reserved, {acct.cash_available} available",
                    code="INSUFFICIENT_FUNDS")
            reserved_cash = need
            await conn.execute(text(
                "UPDATE accounts SET cash_available = cash_available - :n, cash_locked = cash_locked + :n, "
                "updated_at = now() WHERE user_id = :u"), {"n": need, "u": user_id})
        else:
            pos = (await conn.execute(text(
                "SELECT qty_available FROM positions WHERE user_id = :u AND symbol = :s FOR UPDATE"),
                {"u": user_id, "s": req.symbol})).first()
            have = pos.qty_available if pos else 0
            if have < req.qty:
                raise Unprocessable(f"Insufficient shares: selling {req.qty}, {have} available",
                                    code="INSUFFICIENT_SHARES")
            await conn.execute(text(
                "UPDATE positions SET qty_available = qty_available - :q, qty_locked = qty_locked + :q "
                "WHERE user_id = :u AND symbol = :s"), {"q": req.qty, "u": user_id, "s": req.symbol})

        order_id = (await conn.execute(text(
            "INSERT INTO orders (user_id, symbol, client_order_id, side, order_type, tif, limit_price, "
            "reserve_price, qty, reserved_cash, status) VALUES (:u, :s, :c, :side, :t, :tif, :lp, :rp, :q, :rc, "
            "'PENDING') RETURNING id"),
            {"u": user_id, "s": req.symbol, "c": req.client_order_id, "side": req.side, "t": req.order_type,
             "tif": req.tif, "lp": req.price if req.order_type == "LIMIT" else None, "rp": reserve_price,
             "q": req.qty, "rc": reserved_cash})).scalar_one()
        if reserved_cash:
            await conn.execute(text(
                "INSERT INTO ledger_entries (user_id, kind, symbol, cash_delta, locked_delta, cash_after, order_id) "
                "VALUES (:u, 'BUY_RESERVE', :s, :d, :l, :after, :o)"),
                {"u": user_id, "s": req.symbol, "d": -reserved_cash, "l": reserved_cash,
                 "after": acct.cash_available - reserved_cash, "o": order_id})
        return order_id

    # ------------------------------------------------------------------ settle

    async def _settle_with_retry(self, symbol: str, order_id: int, rep) -> SettlementResult:
        delay = 0.1
        for attempt in range(1, self.settle_retries + 1):
            try:
                async with self.db.begin() as conn:
                    result = await self._settle(conn, symbol, order_id, rep)
                    if self.before_settle_commit is not None:
                        await self.before_settle_commit(conn, symbol, order_id)
                return result
            except OperationalError:
                # Connection-level problem: the transaction rolled back, so it is
                # safe to try again (trade ids are UNIQUE, nothing can double-apply).
                if attempt == self.settle_retries:
                    raise
                await asyncio.sleep(delay)
                delay *= 3
        raise AssertionError("unreachable")

    async def _settle(self, conn: AsyncConnection, symbol: str, order_id: int, rep) -> SettlementResult:
        res = SettlementResult()
        trades = list(rep.trades)
        stp_ids = list(rep.self_trade_cancelled)
        order_ids = {order_id, *stp_ids}
        for t in trades:
            order_ids.add(t.buy_order_id)
            order_ids.add(t.sell_order_id)

        # Lock rows in a global order: accounts -> positions -> orders, sorted by key.
        ords = {r.id: dict(r._mapping) for r in (await conn.execute(text(
            "SELECT id, user_id, side, reserve_price, qty, filled_qty, filled_notional, reserved_cash, status "
            "FROM orders WHERE id = ANY(:ids)"), {"ids": list(order_ids)})).all()}
        user_ids = sorted({o["user_id"] for o in ords.values()})
        await conn.execute(text(
            "INSERT INTO positions (user_id, symbol) SELECT u, :s FROM unnest(CAST(:uids AS BIGINT[])) AS u "
            "ON CONFLICT DO NOTHING"), {"s": symbol, "uids": user_ids})
        accts = {r.user_id: dict(r._mapping) for r in (await conn.execute(text(
            "SELECT user_id, cash_available, cash_locked FROM accounts WHERE user_id = ANY(:u) "
            "ORDER BY user_id FOR UPDATE"), {"u": user_ids})).all()}
        pos = {r.user_id: dict(r._mapping) for r in (await conn.execute(text(
            "SELECT user_id, qty_available, qty_locked, cost_basis, realized_pnl FROM positions "
            "WHERE symbol = :s AND user_id = ANY(:u) ORDER BY user_id FOR UPDATE"),
            {"s": symbol, "u": user_ids})).all()}
        locked_orders = (await conn.execute(text(
            "SELECT id, status FROM orders WHERE id = ANY(:ids) ORDER BY id FOR UPDATE"),
            {"ids": list(order_ids)})).all()
        if any(r.status not in LIVE for r in locked_orders):
            raise RuntimeError("settlement touched an order that is no longer live")

        ledger: list[dict[str, Any]] = []

        def entry(uid: int, kind: str, *, cash: int = 0, locked: int = 0, qty: int = 0, oid: int | None = None,
                  trade_idx: int | None = None) -> None:
            ledger.append({"u": uid, "k": kind, "s": symbol, "d": cash, "l": locked, "q": qty,
                           "after": accts[uid]["cash_available"], "o": oid, "ti": trade_idx})

        human = {r.id for r in (await conn.execute(text(
            "SELECT id FROM users WHERE id = ANY(:u) AND NOT is_bot"), {"u": user_ids})).all()}

        # ---- trades
        for idx, t in enumerate(trades):
            q, p = t.qty, t.price
            b, s = ords[t.buy_order_id], ords[t.sell_order_id]
            ba, sa = accts[t.buyer], accts[t.seller]
            bp, sp = pos[t.buyer], pos[t.seller]
            rsv = b["reserve_price"] * q
            cost = p * q
            # buyer: pay `cost` out of locked cash, release price improvement
            ba["cash_locked"] -= rsv
            b["reserved_cash"] -= rsv
            entry(t.buyer, "TRADE_BUY", locked=-cost, qty=q, oid=b["id"], trade_idx=idx)
            if rsv > cost:
                ba["cash_available"] += rsv - cost
                entry(t.buyer, "BUY_RELEASE", cash=rsv - cost, locked=-(rsv - cost), oid=b["id"], trade_idx=idx)
            bp["qty_available"] += q
            bp["cost_basis"] += cost
            # seller: deliver locked shares, realise P&L against average cost
            held = sp["qty_available"] + sp["qty_locked"]
            cost_out = sp["cost_basis"] * q // held
            sp["cost_basis"] -= cost_out
            sp["realized_pnl"] += cost - cost_out
            sp["qty_locked"] -= q
            sa["cash_available"] += cost
            entry(t.seller, "TRADE_SELL", cash=cost, qty=-q, oid=s["id"], trade_idx=idx)
            for o in (b, s):
                o["filled_qty"] += q
                o["filled_notional"] += cost
            res.trades.append({
                "engine_trade_id": t.id, "symbol": symbol, "buy_order_id": b["id"], "sell_order_id": s["id"],
                "buyer_id": t.buyer, "seller_id": t.seller, "price": p, "qty": q,
                "aggressor_side": "BUY" if b["id"] == order_id else "SELL",
                "involves_human": t.buyer in human or t.seller in human,
            })

        # ---- resting orders after fills
        for o in ords.values():
            if o["id"] != order_id and o["id"] not in stp_ids:
                o["status"] = "FILLED" if o["filled_qty"] == o["qty"] else "PARTIALLY_FILLED"

        # ---- self-trade prevention cancelled the user's own resting orders
        for oid in stp_ids:
            self._release(ords[oid], accts, pos, entry)
            ords[oid]["status"] = "CANCELLED"

        # ---- the incoming order
        inc = ords[order_id]
        inc["status"] = STATUS[rep.status]
        inc["reject_reason"] = None if rep.reject_reason.name == "NONE" else rep.reject_reason.name
        if inc["status"] in ("CANCELLED", "REJECTED", "FILLED"):
            self._release(inc, accts, pos, entry)

        # ---- write everything
        if res.trades:
            rows = (await conn.execute(text(
                "INSERT INTO trades (engine_trade_id, symbol, buy_order_id, sell_order_id, buyer_id, seller_id, "
                "price, qty, aggressor_side, involves_human) SELECT * FROM unnest("
                "CAST(:e AS BIGINT[]), CAST(:s AS VARCHAR[]), CAST(:bo AS BIGINT[]), CAST(:so AS BIGINT[]), "
                "CAST(:b AS BIGINT[]), CAST(:se AS BIGINT[]), CAST(:p AS BIGINT[]), CAST(:q AS BIGINT[]), "
                "CAST(:a AS VARCHAR[]), CAST(:h AS BOOLEAN[])) RETURNING id, engine_trade_id, executed_at"),
                {k: [tr[f] for tr in res.trades] for k, f in (
                    ("e", "engine_trade_id"), ("s", "symbol"), ("bo", "buy_order_id"), ("so", "sell_order_id"),
                    ("b", "buyer_id"), ("se", "seller_id"), ("p", "price"), ("q", "qty"), ("a", "aggressor_side"),
                    ("h", "involves_human"))})).all()
            by_engine = {r.engine_trade_id: r for r in rows}
            for tr in res.trades:
                r = by_engine[tr["engine_trade_id"]]
                tr["id"] = r.id
                tr["executed_at"] = r.executed_at.isoformat()
            for e in ledger:
                if e["ti"] is not None:
                    e["t"] = res.trades[e["ti"]]["id"]
        for e in ledger:
            e.setdefault("t", None)

        await conn.execute(text(
            "UPDATE accounts SET cash_available = :a, cash_locked = :l, updated_at = now() WHERE user_id = :u"),
            [{"a": a["cash_available"], "l": a["cash_locked"], "u": uid} for uid, a in accts.items()])
        await conn.execute(text(
            "UPDATE positions SET qty_available = :qa, qty_locked = :ql, cost_basis = :cb, realized_pnl = :rp "
            "WHERE user_id = :u AND symbol = :s"),
            [{"qa": p["qty_available"], "ql": p["qty_locked"], "cb": p["cost_basis"], "rp": p["realized_pnl"],
              "u": uid, "s": symbol} for uid, p in pos.items()])
        await conn.execute(text(
            "UPDATE orders SET status = :st, filled_qty = :f, filled_notional = :n, reserved_cash = :rc, "
            "reject_reason = COALESCE(:rr, reject_reason), updated_at = now() WHERE id = :id"),
            [{"st": o["status"], "f": o["filled_qty"], "n": o["filled_notional"], "rc": o["reserved_cash"],
              "rr": o.get("reject_reason"), "id": o["id"]} for o in ords.values()])
        if ledger:
            await conn.execute(text(
                "INSERT INTO ledger_entries (user_id, kind, symbol, cash_delta, locked_delta, qty_delta, cash_after, "
                "order_id, trade_id) VALUES (:u, :k, :s, :d, :l, :q, :after, :o, :t)"), ledger)

        res.touched_orders = set(ords)
        for tr in res.trades:
            fill = {k: tr[k] for k in ("id", "symbol", "price", "qty", "executed_at")}
            res.fills.append((tr["buyer_id"], {**fill, "side": "BUY", "order_id": tr["buy_order_id"]}))
            res.fills.append((tr["seller_id"], {**fill, "side": "SELL", "order_id": tr["sell_order_id"]}))
        return res

    @staticmethod
    def _release(o: dict[str, Any], accts: dict, pos: dict, entry) -> None:
        """Release whatever this order still has reserved (it will not rest)."""
        uid = o["user_id"]
        if o["side"] == "BUY":
            amt = o["reserved_cash"]
            if amt:
                accts[uid]["cash_locked"] -= amt
                accts[uid]["cash_available"] += amt
                o["reserved_cash"] = 0
                entry(uid, "BUY_RELEASE", cash=amt, locked=-amt, oid=o["id"])
        else:
            remaining = o["qty"] - o["filled_qty"]
            pos[uid]["qty_locked"] -= remaining
            pos[uid]["qty_available"] += remaining

    # ------------------------------------------------------------------ cancel

    async def cancel(self, user_id: int, order_id: int) -> dict[str, Any]:
        async with self.db.connect() as conn:
            row = (await conn.execute(text("SELECT symbol, user_id FROM orders WHERE id = :id"),
                                      {"id": order_id})).first()
        if row is None or row.user_id != user_id:
            raise NotFound("Order not found", code="ORDER_NOT_FOUND")
        symbol = row.symbol
        async with self.gw.locks[symbol]:
            if symbol in self.halted:
                raise ServiceUnavailable(f"{symbol} is temporarily halted", code="SYMBOL_HALTED")
            engine_touched = False
            try:
                async with self.db.begin() as conn:
                    await conn.execute(text("SELECT 1 FROM accounts WHERE user_id = :u FOR UPDATE"), {"u": user_id})
                    await conn.execute(text(
                        "SELECT 1 FROM positions WHERE user_id = :u AND symbol = :s FOR UPDATE"),
                        {"u": user_id, "s": symbol})
                    o = (await conn.execute(text(
                        "SELECT id, user_id, side, qty, filled_qty, reserved_cash, status FROM orders "
                        "WHERE id = :id FOR UPDATE"), {"id": order_id})).one()
                    if o.status not in RESTING:
                        raise Conflict(f"Order is {o.status} and cannot be cancelled", code="ORDER_NOT_OPEN")
                    result = self.gw.cancel(symbol, order_id)
                    engine_touched = result.ok
                    if not result.ok or result.cancelled_qty != o.qty - o.filled_qty:
                        raise RuntimeError(f"engine/db mismatch on cancel of {order_id}: {result.reject_reason}")
                    await self._cancel_release(conn, symbol, dict(o._mapping))
            except AppError:
                raise
            except Exception as exc:
                log(logger, logging.ERROR, "cancel failed; re-synchronising symbol", symbol=symbol,
                    order_id=order_id, error=repr(exc), engine_touched=engine_touched)
                await self._resync(symbol)
                raise ServiceUnavailable("Cancel could not be completed; please retry",
                                         code="CANCEL_FAILED") from exc
        order = await self.get(user_id, order_id)
        if self.on_settled is not None:
            await self.on_settled(symbol, SettlementResult(touched_orders={order_id}))
        return order

    async def _cancel_release(self, conn: AsyncConnection, symbol: str, o: dict[str, Any]) -> None:
        uid = o["user_id"]
        if o["side"] == "BUY":
            amt = o["reserved_cash"]
            after = (await conn.execute(text(
                "UPDATE accounts SET cash_available = cash_available + :a, cash_locked = cash_locked - :a, "
                "updated_at = now() WHERE user_id = :u RETURNING cash_available"), {"a": amt, "u": uid})).scalar_one()
            if amt:
                await conn.execute(text(
                    "INSERT INTO ledger_entries (user_id, kind, symbol, cash_delta, locked_delta, cash_after, "
                    "order_id) VALUES (:u, 'BUY_RELEASE', :s, :a, :l, :after, :o)"),
                    {"u": uid, "s": symbol, "a": amt, "l": -amt, "after": after, "o": o["id"]})
        else:
            rem = o["qty"] - o["filled_qty"]
            await conn.execute(text(
                "UPDATE positions SET qty_available = qty_available + :q, qty_locked = qty_locked - :q "
                "WHERE user_id = :u AND symbol = :s"), {"q": rem, "u": uid, "s": symbol})
        await conn.execute(text(
            "UPDATE orders SET status = 'CANCELLED', reserved_cash = 0, updated_at = now() WHERE id = :id"),
            {"id": o["id"]})

    # ------------------------------------------------------------------ recovery

    async def _reject_pending(self, conn: AsyncConnection, o: dict[str, Any], reason: str) -> None:
        await self._cancel_release(conn, o["symbol"], o)
        await conn.execute(text("UPDATE orders SET status = 'REJECTED', reject_reason = :r WHERE id = :id"),
                           {"r": reason, "id": o["id"]})

    async def rebuild_book(self, symbol: str) -> int:
        """Rebuild one symbol's in-memory book from the database (source of truth)."""
        async with self.db.connect() as conn:
            rows = (await conn.execute(text(
                "SELECT id, user_id, side, limit_price, qty, filled_qty FROM orders "
                "WHERE symbol = :s AND status IN ('OPEN', 'PARTIALLY_FILLED') ORDER BY id"), {"s": symbol})).all()
        self.gw.reset(symbol)
        for r in rows:
            rep = self.gw.restore(symbol, r.id, r.user_id, r.side, r.limit_price, r.qty - r.filled_qty, r.qty)
            if STATUS[rep.status] == "REJECTED":
                log(logger, logging.ERROR, "order could not be restored", symbol=symbol, order_id=r.id,
                    reason=rep.reject_reason.name)
        return len(rows)

    async def _resync(self, symbol: str, failed_order_id: int | None = None) -> None:
        """Called with the symbol lock held after a failure between engine and DB."""
        self.halted.add(symbol)
        try:
            async with self.db.begin() as conn:
                pending = (await conn.execute(text(
                    "SELECT id, user_id, symbol, side, qty, filled_qty, reserved_cash FROM orders "
                    "WHERE symbol = :s AND status = 'PENDING' FOR UPDATE"), {"s": symbol})).all()
                for p in pending:
                    await self._reject_pending(conn, dict(p._mapping), "SETTLEMENT_FAILED")
            await self.rebuild_book(symbol)
            self.halted.discard(symbol)
            log(logger, logging.WARNING, "symbol re-synchronised from database", symbol=symbol)
        except Exception as exc:  # DB still unavailable: keep halted and retry in the background
            log(logger, logging.ERROR, "re-sync failed, will retry", symbol=symbol, error=repr(exc))
            asyncio.get_running_loop().create_task(self._heal_later(symbol))

    async def _heal_later(self, symbol: str, delay: float = 2.0) -> None:
        await asyncio.sleep(delay)
        async with self.gw.locks[symbol]:
            if symbol in self.halted:
                await self._resync(symbol)

    async def recover_all(self) -> dict[str, int]:
        """Startup recovery: reject orders stuck in PENDING, rebuild every book,
        and move the engine's trade-id counter past ids already persisted."""
        async with self.db.begin() as conn:
            pending = (await conn.execute(text(
                "SELECT id, user_id, symbol, side, qty, filled_qty, reserved_cash FROM orders "
                "WHERE status = 'PENDING' ORDER BY id FOR UPDATE"))).all()
            for p in pending:
                await self._reject_pending(conn, dict(p._mapping), "RECOVERED_PENDING")
            max_trade = (await conn.execute(text("SELECT COALESCE(MAX(engine_trade_id), 0) FROM trades"))).scalar_one()
        self.gw.set_next_trade_id(max_trade + 1)
        restored = {}
        for symbol in self.gw.locks:
            restored[symbol] = await self.rebuild_book(symbol)
        log(logger, logging.INFO, "recovery complete", rejected_pending=len(pending), restored=restored,
            next_trade_id=max_trade + 1)
        return restored

    # ------------------------------------------------------------------ queries

    async def _find_by_client_id(self, user_id: int, coid: str):
        async with self.db.connect() as conn:
            return (await conn.execute(text(
                f"SELECT {ORDER_COLUMNS} FROM orders WHERE user_id = :u AND client_order_id = :c"),
                {"u": user_id, "c": coid})).first()

    async def get(self, user_id: int, order_id: int) -> dict[str, Any]:
        async with self.db.connect() as conn:
            row = (await conn.execute(text(f"SELECT {ORDER_COLUMNS} FROM orders WHERE id = :id AND user_id = :u"),
                                      {"id": order_id, "u": user_id})).first()
        if row is None:
            raise NotFound("Order not found", code="ORDER_NOT_FOUND")
        return order_out(row)

    async def list(self, user_id: int, *, status: str = "all", symbol: str | None = None,
                   limit: int = 100, before_id: int | None = None) -> list[dict[str, Any]]:
        where = ["user_id = :u"]
        params: dict[str, Any] = {"u": user_id, "lim": limit}
        if status == "open":
            where.append("status IN ('PENDING', 'OPEN', 'PARTIALLY_FILLED')")
        elif status == "closed":
            where.append("status IN ('FILLED', 'CANCELLED', 'REJECTED')")
        if symbol:
            where.append("symbol = :s")
            params["s"] = symbol
        if before_id:
            where.append("id < :b")
            params["b"] = before_id
        async with self.db.connect() as conn:
            rows = (await conn.execute(text(
                f"SELECT {ORDER_COLUMNS} FROM orders WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT :lim"),
                params)).all()
        return [order_out(r) for r in rows]

    async def orders_by_ids(self, ids: set[int]) -> list[dict[str, Any]]:
        if not ids:
            return []
        async with self.db.connect() as conn:
            rows = (await conn.execute(text(f"SELECT {ORDER_COLUMNS} FROM orders WHERE id = ANY(:ids)"),
                                       {"ids": list(ids)})).all()
        out = []
        for r in rows:
            o = order_out(r)
            o["user_id"] = r.user_id
            out.append(o)
        return out
