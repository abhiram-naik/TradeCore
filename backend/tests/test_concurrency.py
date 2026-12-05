"""Concurrent submissions through the full stack (API -> Postgres -> engine)."""

from __future__ import annotations

import asyncio
import random

CASH = 10_000_000


async def test_many_concurrent_orders_keep_books_and_balances_consistent(env):
    users = [await env.user() for _ in range(8)]
    for u in users:
        for sym in ("NOVR", "QBTX"):
            await env.grant_shares(u, sym, 500, 10_000)
    rng = random.Random(7)

    async def trader(u):
        for _ in range(25):
            sym = rng.choice(["NOVR", "QBTX"])
            side = rng.choice(["BUY", "SELL"])
            if rng.random() < 0.2:
                await u.order(side, rng.randint(1, 20), order_type="MARKET", symbol=sym, expect=None)
            else:
                await u.order(side, rng.randint(1, 20), 10_000 + rng.randint(-15, 15), symbol=sym, expect=None)
            if rng.random() < 0.2:
                opens = await u.get("/api/orders?status=open")
                if opens:
                    await env.client.delete(f"/api/orders/{rng.choice(opens)['id']}", headers=u.h)

    await asyncio.gather(*(trader(u) for u in users))
    trades = (await env.client.get("/api/instruments/NOVR/trades?limit=500")).json()
    assert trades, "expected some executions"
    await env.assert_consistent()


async def test_concurrent_buys_cannot_overspend(env):
    u = await env.user()
    # 20 concurrent orders each reserving 1,000,000 cents; only 10 fit in 10,000,000.
    results = await asyncio.gather(*(
        u.order("BUY", 100, 10_000, symbol=("NOVR", "QBTX", "HLXB", "ORBF")[i % 4], expect=None)
        for i in range(20)))
    ok = [r for r in results if "id" in r]
    rejected = [r for r in results if r.get("error", {}).get("code") == "INSUFFICIENT_FUNDS"]
    assert len(ok) == 10 and len(rejected) == 10
    acct = await u.account()
    assert acct["cash_available"] == 0 and acct["cash_locked"] == CASH
    await env.assert_consistent()


async def test_concurrent_duplicate_requests_create_one_order(env):
    u = await env.user()
    results = await asyncio.gather(*(
        env.client.post("/api/orders", headers={**u.h, "Idempotency-Key": "same-key"},
                        json={"symbol": "NOVR", "side": "BUY", "order_type": "LIMIT", "qty": 2, "price_cents": 9_000})
        for _ in range(10)))
    assert {r.status_code for r in results} <= {200, 201}
    assert sum(r.status_code == 201 for r in results) == 1
    assert len({r.json()["id"] for r in results}) == 1
    assert (await u.account())["cash_locked"] == 18_000
    await env.assert_consistent()


async def test_concurrent_cancel_and_fill_race(env):
    """A user cancels while a counterparty tries to fill the same order. Exactly
    one wins; balances stay consistent either way."""
    for _ in range(10):
        seller, buyer = await env.user(), await env.user()
        await env.grant_shares(seller, "NOVR", 10, 9_000)
        s = await seller.order("SELL", 10, 10_000)
        cancel, fill = await asyncio.gather(
            env.client.delete(f"/api/orders/{s['id']}", headers=seller.h),
            buyer.order("BUY", 10, 10_000, expect=None))
        if cancel.status_code == 200:
            assert fill["filled_qty"] == 0
        else:
            assert cancel.status_code == 409 and fill["filled_qty"] == 10
    await env.assert_consistent()
