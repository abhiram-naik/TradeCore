"""Test fixtures. Tests run against a REAL PostgreSQL database
(TEST_DATABASE_URL, default postgresql://tradecore:tradecore@localhost:5432/tradecore_test),
migrated with Alembic, and the REAL C++ engine module."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from app.core.config import Settings, get_settings
from app.main import create_app

TEST_DB = os.environ.get("TEST_DATABASE_URL", "postgresql://tradecore:tradecore@localhost:5432/tradecore_test")

os.environ["BCRYPT_ROUNDS"] = "4"   # fast hashing in tests only
get_settings.cache_clear()


def make_settings(**overrides) -> Settings:
    base = dict(database_url=TEST_DB, simulator_enabled=False, bcrypt_rounds=4, order_rate_per_sec=10_000,
                order_burst=10_000, auth_rate_per_min=100_000, log_level="WARNING")
    base.update(overrides)
    return Settings(**base)


SYNC_URL = make_settings().database_url


def ensure_database(url: str) -> None:
    """Create the test database if it does not exist (e.g. a fresh docker compose db)."""
    from sqlalchemy.engine import make_url

    u = make_url(url)
    admin = create_engine(u.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        if not c.execute(text("SELECT 1 FROM pg_database WHERE datname = :d"), {"d": u.database}).first():
            c.execute(text(f'CREATE DATABASE "{u.database}"'))
    admin.dispose()


@pytest.fixture(scope="session", autouse=True)
def migrated_db():
    ensure_database(SYNC_URL)
    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "migrations"))
    cfg.attributes["database_url"] = SYNC_URL
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    yield


def truncate() -> None:
    eng = create_engine(SYNC_URL)
    with eng.begin() as c:
        c.execute(text("TRUNCATE ledger_entries, trades, orders, positions, accounts, users RESTART IDENTITY CASCADE"))
    eng.dispose()


@asynccontextmanager
async def running_app(**overrides) -> AsyncIterator[tuple[object, httpx.AsyncClient]]:
    app = create_app(make_settings(**overrides))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield app, client


@pytest.fixture
async def env():
    truncate()
    async with running_app() as (app, client):
        yield Env(app, client)


class Env:
    def __init__(self, app, client: httpx.AsyncClient) -> None:
        self.app = app
        self.client = client
        self.svc = app.state.services
        self._n = 0

    async def user(self, name: str | None = None, password: str = "password123") -> User:
        self._n += 1
        name = name or f"user{self._n}"
        r = await self.client.post("/api/auth/register", json={"username": name, "password": password})
        assert r.status_code == 201, r.text
        body = r.json()
        return User(self, body["user"]["id"], name, body["access_token"])

    async def grant_shares(self, user: User, symbol: str, qty: int, price: int) -> None:
        """Give a user inventory (test-only helper, recorded as SHARE_GRANT so the
        share-conservation audit still balances)."""
        async with self.app.state.db.begin() as c:
            await c.execute(text(
                "INSERT INTO positions (user_id, symbol, qty_available, cost_basis) VALUES (:u, :s, :q, :c) "
                "ON CONFLICT (user_id, symbol) DO UPDATE SET qty_available = positions.qty_available + :q, "
                "cost_basis = positions.cost_basis + :c"), {"u": user.id, "s": symbol, "q": qty, "c": qty * price})
            cash = (await c.execute(text("SELECT cash_available FROM accounts WHERE user_id = :u"),
                                    {"u": user.id})).scalar_one()
            await c.execute(text(
                "INSERT INTO ledger_entries (user_id, kind, symbol, qty_delta, cash_after) "
                "VALUES (:u, 'SHARE_GRANT', :s, :q, :c)"), {"u": user.id, "s": symbol, "q": qty, "c": cash})

    async def audit(self) -> dict:
        r = await self.client.get("/api/system/audit")
        assert r.status_code == 200
        return r.json()

    async def assert_consistent(self) -> None:
        a = await self.audit()
        assert a["ok"], {k: v for k, v in a["checks"].items() if not v["ok"]}


class User:
    def __init__(self, env: Env, uid: int, name: str, token: str) -> None:
        self.env = env
        self.id = uid
        self.name = name
        self.token = token
        self.h = {"Authorization": f"Bearer {token}"}

    async def order(self, side: str, qty: int, price: int | None = None, symbol: str = "NOVR",
                    order_type: str | None = None, expect: int | None = 201, **extra) -> dict:
        body = {"symbol": symbol, "side": side, "qty": qty,
                "order_type": order_type or ("LIMIT" if price is not None else "MARKET"), **extra}
        if price is not None:
            body["price_cents"] = price
        r = await self.env.client.post("/api/orders", json=body, headers=self.h)
        if expect is not None:
            assert r.status_code == expect, r.text
        return r.json()

    async def cancel(self, order_id: int, expect: int = 200) -> dict:
        r = await self.env.client.delete(f"/api/orders/{order_id}", headers=self.h)
        assert r.status_code == expect, r.text
        return r.json()

    async def get(self, path: str) -> dict | list:
        r = await self.env.client.get(path, headers=self.h)
        assert r.status_code == 200, r.text
        return r.json()

    async def account(self) -> dict:
        return await self.get("/api/account")

    async def portfolio(self) -> dict:
        return await self.get("/api/portfolio")
