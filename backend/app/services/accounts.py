"""Users, accounts, portfolio valuation and the cash ledger."""

from __future__ import annotations

import re
import secrets
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.errors import Conflict, NotFound, Unauthorized, Unprocessable
from app.core.security import hash_password, verify_password

USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,32}$")


class AccountService:
    def __init__(self, db: AsyncEngine, initial_cash: int) -> None:
        self.db = db
        self.initial_cash = initial_cash

    async def register(self, username: str, password: str) -> dict[str, Any]:
        if not USERNAME_RE.match(username):
            raise Unprocessable("Username must be 3-32 letters, digits or underscores", code="INVALID_USERNAME")
        if not 8 <= len(password) <= 128:
            raise Unprocessable("Password must be 8-128 characters", code="INVALID_PASSWORD")
        pw = hash_password(password)
        try:
            async with self.db.begin() as conn:
                return await self.create_user(conn, username, pw, cash=self.initial_cash)
        except IntegrityError as exc:
            raise Conflict("Username is already taken", code="USERNAME_TAKEN") from exc

    async def register_demo(self) -> tuple[dict[str, Any], str]:
        username = f"demo_{secrets.token_hex(4)}"
        password = secrets.token_urlsafe(18)
        return await self.register(username, password), password

    @staticmethod
    async def create_user(conn: AsyncConnection, username: str, password_hash: str, *, cash: int,
                          is_bot: bool = False) -> dict[str, Any]:
        uid = (await conn.execute(text(
            "INSERT INTO users (username, password_hash, is_bot) VALUES (:n, :p, :b) RETURNING id"),
            {"n": username, "p": password_hash, "b": is_bot})).scalar_one()
        await conn.execute(text("INSERT INTO accounts (user_id, cash_available) VALUES (:u, :c)"),
                           {"u": uid, "c": cash})
        await conn.execute(text(
            "INSERT INTO ledger_entries (user_id, kind, cash_delta, cash_after, note) "
            "VALUES (:u, 'DEPOSIT', :c, :c, 'Initial simulated cash')"), {"u": uid, "c": cash})
        return {"id": uid, "username": username, "is_bot": is_bot}

    async def authenticate(self, username: str, password: str) -> dict[str, Any]:
        async with self.db.connect() as conn:
            row = (await conn.execute(text(
                "SELECT id, username, password_hash, is_bot FROM users WHERE lower(username) = lower(:n)"),
                {"n": username})).first()
        if row is None or row.is_bot or not verify_password(password, row.password_hash):
            raise Unauthorized("Invalid username or password", code="INVALID_CREDENTIALS")
        return {"id": row.id, "username": row.username}

    async def user(self, user_id: int) -> dict[str, Any]:
        async with self.db.connect() as conn:
            row = (await conn.execute(text("SELECT id, username, is_bot, created_at FROM users WHERE id = :u"),
                                      {"u": user_id})).first()
        if row is None:
            raise NotFound("User not found")
        return {"id": row.id, "username": row.username, "created_at": row.created_at.isoformat()}

    async def account(self, user_id: int) -> dict[str, Any]:
        async with self.db.connect() as conn:
            a = (await conn.execute(text(
                "SELECT cash_available, cash_locked, updated_at FROM accounts WHERE user_id = :u"),
                {"u": user_id})).one()
        return {"cash_available": a.cash_available, "cash_locked": a.cash_locked,
                "cash_total": a.cash_available + a.cash_locked, "updated_at": a.updated_at.isoformat()}

    async def portfolio(self, user_id: int, prices: dict[str, int]) -> dict[str, Any]:
        """Value positions at the last traded price (reference price if no trades yet).
        Every figure is integer cents; average cost is reported as total cost basis
        so the client can divide without the server rounding."""
        acct = await self.account(user_id)
        async with self.db.connect() as conn:
            rows = (await conn.execute(text(
                "SELECT p.symbol, i.name, p.qty_available, p.qty_locked, p.cost_basis, p.realized_pnl "
                "FROM positions p JOIN instruments i USING (symbol) WHERE p.user_id = :u "
                "AND (p.qty_available + p.qty_locked > 0 OR p.realized_pnl <> 0) ORDER BY p.symbol"),
                {"u": user_id})).all()
        holdings = []
        mv_total = unreal_total = realized_total = cost_total = 0
        for r in rows:
            qty = r.qty_available + r.qty_locked
            px = prices.get(r.symbol, 0)
            mv = qty * px
            unreal = mv - r.cost_basis
            holdings.append({
                "symbol": r.symbol, "name": r.name, "qty": qty, "qty_available": r.qty_available,
                "qty_locked": r.qty_locked, "cost_basis": r.cost_basis, "last_price": px, "market_value": mv,
                "unrealized_pnl": unreal, "realized_pnl": r.realized_pnl,
            })
            mv_total += mv
            unreal_total += unreal
            realized_total += r.realized_pnl
            cost_total += r.cost_basis
        return {
            **acct,
            "holdings": holdings,
            "market_value": mv_total,
            "cost_basis": cost_total,
            "unrealized_pnl": unreal_total,
            "realized_pnl": realized_total,
            "total_value": acct["cash_total"] + mv_total,
        }

    async def ledger(self, user_id: int, limit: int = 100, before_id: int | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"u": user_id, "l": limit}
        cond = ""
        if before_id:
            cond = "AND id < :b"
            params["b"] = before_id
        async with self.db.connect() as conn:
            rows = (await conn.execute(text(
                f"SELECT id, kind, symbol, cash_delta, locked_delta, qty_delta, cash_after, order_id, trade_id, note, "
                f"created_at FROM ledger_entries WHERE user_id = :u {cond} ORDER BY id DESC LIMIT :l"), params)).all()
        return [{**dict(r._mapping), "created_at": r.created_at.isoformat()} for r in rows]

    async def my_trades(self, user_id: int, limit: int = 100, symbol: str | None = None) -> list[dict[str, Any]]:
        cond = "AND symbol = :s" if symbol else ""
        async with self.db.connect() as conn:
            rows = (await conn.execute(text(
                f"""
                SELECT * FROM (
                  (SELECT id, symbol, price, qty, 'BUY' AS side, buy_order_id AS order_id, aggressor_side = 'BUY'
                          AS is_taker, executed_at FROM trades WHERE buyer_id = :u {cond}
                   ORDER BY id DESC LIMIT :l)
                  UNION ALL
                  (SELECT id, symbol, price, qty, 'SELL', sell_order_id, aggressor_side = 'SELL', executed_at
                   FROM trades WHERE seller_id = :u {cond} ORDER BY id DESC LIMIT :l)
                ) t ORDER BY id DESC LIMIT :l
                """), {"u": user_id, "l": limit, "s": symbol})).all()
        return [{**dict(r._mapping), "notional": r.price * r.qty, "executed_at": r.executed_at.isoformat()}
                for r in rows]
