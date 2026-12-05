"""Failure injection: database errors between the engine and settlement, and
crash recovery on startup."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from tests.conftest import Env, running_app, truncate

CASH = 10_000_000


async def test_settlement_failure_rolls_back_and_resyncs_engine(env):
    seller, buyer = await env.user(), await env.user()
    await env.grant_shares(seller, "NOVR", 10, 9_000)
    resting = await seller.order("SELL", 10, 10_000)

    async def boom(conn, symbol, order_id):
        raise RuntimeError("injected failure inside settlement transaction")

    env.svc.orders.before_settle_commit = boom
    r = await buyer.order("BUY", 4, 10_000, expect=503)
    assert r["error"]["code"] == "SETTLEMENT_FAILED"
    env.svc.orders.before_settle_commit = None

    # Nothing was settled: buyer's cash fully released, seller's order untouched
    acct = await buyer.account()
    assert acct["cash_available"] == CASH and acct["cash_locked"] == 0
    still = await seller.get(f"/api/orders/{resting['id']}")
    assert still["status"] == "OPEN" and still["remaining_qty"] == 10
    # Engine book was rebuilt from the database: the 4 shares it had matched are back
    book = (await env.client.get("/api/instruments/NOVR/book")).json()
    assert book["asks"][0]["qty"] == 10
    rejected = (await buyer.get("/api/orders"))[0]
    assert rejected["status"] == "REJECTED" and rejected["reject_reason"] == "SETTLEMENT_FAILED"
    assert "NOVR" not in env.svc.orders.halted
    await env.assert_consistent()

    # Trading continues normally afterwards
    ok = await buyer.order("BUY", 4, 10_000)
    assert ok["status"] == "FILLED"
    await env.assert_consistent()


async def test_transient_db_error_is_retried(env):
    seller, buyer = await env.user(), await env.user()
    await env.grant_shares(seller, "NOVR", 10, 9_000)
    await seller.order("SELL", 10, 10_000)
    calls = {"n": 0}

    async def flaky(conn, symbol, order_id):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OperationalError("COMMIT", {}, Exception("connection reset (injected)"))

    env.svc.orders.before_settle_commit = flaky
    o = await buyer.order("BUY", 10, 10_000)
    env.svc.orders.before_settle_commit = None
    assert o["status"] == "FILLED" and calls["n"] == 2
    trades = (await env.client.get("/api/instruments/NOVR/trades")).json()
    assert len(trades) == 1   # retried, but settled exactly once
    await env.assert_consistent()


async def test_cancel_failure_resyncs(env):
    u = await env.user()
    o = await u.order("BUY", 5, 9_000)

    async def broken_release(conn, symbol, order):
        raise RuntimeError("injected")

    orig = env.svc.orders._cancel_release
    env.svc.orders._cancel_release = broken_release
    r = await u.cancel(o["id"], expect=503)
    env.svc.orders._cancel_release = orig
    assert r["error"]["code"] == "CANCEL_FAILED"
    # DB rolled back -> order still open, and the engine got it back via resync
    assert (await u.get(f"/api/orders/{o['id']}"))["status"] == "OPEN"
    assert (await env.client.get("/api/instruments/NOVR/book")).json()["best_bid"] == 9_000
    await env.assert_consistent()
    await u.cancel(o["id"])
    await env.assert_consistent()


async def test_restart_rebuilds_books_and_rejects_stuck_pending_orders():
    truncate()
    async with running_app() as (app, client):
        env = Env(app, client)
        seller, buyer = await env.user("seller"), await env.user("buyer")
        await env.grant_shares(seller, "NOVR", 100, 9_000)
        a = await seller.order("SELL", 10, 10_100)
        b = await seller.order("SELL", 10, 10_100)
        await buyer.order("BUY", 4, 10_100)              # partially fills a
        await buyer.order("BUY", 5, 9_900)
        # Simulate a crash between transaction A and the engine: a PENDING order
        # with cash reserved that the engine never saw.
        async with app.state.db.begin() as c:
            await c.execute(text("UPDATE accounts SET cash_available = cash_available - 5000, "
                                 "cash_locked = cash_locked + 5000 WHERE user_id = :u"), {"u": buyer.id})
            await c.execute(text(
                "INSERT INTO orders (user_id, symbol, side, order_type, tif, limit_price, reserve_price, qty, "
                "reserved_cash, status) VALUES (:u, 'NOVR', 'BUY', 'LIMIT', 'GTC', 5000, 5000, 1, 5000, 'PENDING')"),
                {"u": buyer.id})
        before = app.state.services.gw.resting("NOVR")
        last_trade = app.state.services.gw.ex.peek_next_trade_id()

    async with running_app() as (app2, client2):           # "restart"
        env2 = Env(app2, client2)
        gw = app2.state.services.gw
        assert gw.resting("NOVR") == before
        assert gw.ex.peek_next_trade_id() >= 2
        assert last_trade >= 2
        orders = gw.ex.orders("NOVR")
        asks = [o.id for o in orders if o.price == 10_100]
        assert asks == [a["id"], b["id"]]                  # time priority preserved
        acct = (await client2.get("/api/account", headers=buyer.h)).json()
        assert acct["cash_locked"] == 5 * 9_900            # only the real resting bid
        a2 = await env2.audit()
        assert a2["ok"], a2
        # The restored book keeps trading correctly
        r = await client2.post("/api/orders", headers=buyer.h, json={
            "symbol": "NOVR", "side": "BUY", "order_type": "LIMIT", "qty": 6, "price_cents": 10_100})
        assert r.json()["status"] == "FILLED"
        assert (await client2.get(f"/api/orders/{a['id']}", headers=seller.h)).json()["status"] == "FILLED"
        assert (await env2.audit())["ok"]
