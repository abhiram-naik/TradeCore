"""End-to-end order lifecycle through API -> Postgres -> C++ engine."""

from __future__ import annotations

import pytest

CASH = 10_000_000


async def test_limit_buy_rests_and_reserves_cash(env):
    u = await env.user()
    o = await u.order("BUY", 10, 10_000)
    assert o["status"] == "OPEN" and o["remaining_qty"] == 10
    acct = await u.account()
    assert acct["cash_locked"] == 100_000 and acct["cash_available"] == CASH - 100_000
    book = (await env.client.get("/api/instruments/NOVR/book")).json()
    assert book["best_bid"] == 10_000 and book["bids"][0]["qty"] == 10
    await env.assert_consistent()


async def test_match_at_resting_price_with_price_improvement(env):
    seller, buyer = await env.user(), await env.user()
    await env.grant_shares(seller, "NOVR", 100, 9_000)
    s = await seller.order("SELL", 10, 10_000)
    b = await buyer.order("BUY", 10, 10_500)          # willing to pay 105.00, trades at 100.00
    assert b["status"] == "FILLED" and b["filled_notional"] == 100_000
    acct = await buyer.account()
    assert acct["cash_locked"] == 0
    assert acct["cash_available"] == CASH - 100_000     # 5.00/share improvement refunded
    sell_after = await seller.get(f"/api/orders/{s['id']}")
    assert sell_after["status"] == "FILLED"
    sacct = await seller.account()
    assert sacct["cash_available"] == CASH + 100_000
    trades = (await env.client.get("/api/instruments/NOVR/trades")).json()
    assert trades[0]["price"] == 10_000 and trades[0]["qty"] == 10 and trades[0]["aggressor_side"] == "BUY"
    await env.assert_consistent()


async def test_price_time_priority_across_users(env):
    s1, s2, s3, buyer = await env.user(), await env.user(), await env.user(), await env.user()
    for s in (s1, s2, s3):
        await env.grant_shares(s, "NOVR", 50, 10_000)
    a = await s1.order("SELL", 10, 10_100)
    b = await s2.order("SELL", 10, 10_000)   # better price, arrived later
    c = await s3.order("SELL", 10, 10_000)   # same price as b, arrived after b
    await buyer.order("BUY", 15, 10_100)
    assert (await s2.get(f"/api/orders/{b['id']}"))["status"] == "FILLED"
    oc = await s3.get(f"/api/orders/{c['id']}")
    assert oc["status"] == "PARTIALLY_FILLED" and oc["filled_qty"] == 5
    assert (await s1.get(f"/api/orders/{a['id']}"))["filled_qty"] == 0
    await env.assert_consistent()


async def test_partial_fill_then_cancel_releases_remainder(env):
    seller, buyer = await env.user(), await env.user()
    await env.grant_shares(seller, "NOVR", 4, 9_000)
    await seller.order("SELL", 4, 10_000)
    b = await buyer.order("BUY", 10, 10_000)
    assert b["status"] == "PARTIALLY_FILLED" and b["filled_qty"] == 4 and b["remaining_qty"] == 6
    assert (await buyer.account())["cash_locked"] == 60_000
    c = await buyer.cancel(b["id"])
    assert c["status"] == "CANCELLED" and c["filled_qty"] == 4
    acct = await buyer.account()
    assert acct["cash_locked"] == 0 and acct["cash_available"] == CASH - 40_000
    pf = await buyer.portfolio()
    assert pf["holdings"][0]["qty"] == 4 and pf["holdings"][0]["cost_basis"] == 40_000
    await env.assert_consistent()


async def test_cancel_sell_returns_shares(env):
    seller = await env.user()
    await env.grant_shares(seller, "QBTX", 30, 6_000)
    o = await seller.order("SELL", 20, 7_000, symbol="QBTX")
    pf = await seller.portfolio()
    assert pf["holdings"][0]["qty_locked"] == 20 and pf["holdings"][0]["qty_available"] == 10
    await seller.cancel(o["id"])
    pf = await seller.portfolio()
    assert pf["holdings"][0]["qty_locked"] == 0 and pf["holdings"][0]["qty_available"] == 30
    await env.assert_consistent()


async def test_cancel_rules(env):
    u, other, seller = await env.user(), await env.user(), await env.user()
    o = await u.order("BUY", 1, 5_000)
    await other.cancel(o["id"], expect=404)              # not your order
    await u.cancel(o["id"])
    r = await u.cancel(o["id"], expect=409)              # already cancelled
    assert r["error"]["code"] == "ORDER_NOT_OPEN"
    await env.grant_shares(seller, "NOVR", 1, 5_000)
    s = await seller.order("SELL", 1, 5_000)
    await u.order("BUY", 1, 5_000)
    await seller.cancel(s["id"], expect=409)             # already filled
    await u.cancel(999_999, expect=404)
    await env.assert_consistent()


async def test_market_buy_sweeps_levels_and_ioc_remainder_released(env):
    seller, buyer = await env.user(), await env.user()
    await env.grant_shares(seller, "NOVR", 100, 9_000)
    await seller.order("SELL", 5, 10_000)
    await seller.order("SELL", 5, 10_200)
    o = await buyer.order("BUY", 20, order_type="MARKET")
    assert o["status"] == "CANCELLED" and o["filled_qty"] == 10
    assert o["filled_notional"] == 5 * 10_000 + 5 * 10_200
    acct = await buyer.account()
    assert acct["cash_locked"] == 0 and acct["cash_available"] == CASH - o["filled_notional"]
    await env.assert_consistent()


async def test_market_protection_limits_slippage(env):
    seller, buyer = await env.user(), await env.user()
    await env.grant_shares(seller, "NOVR", 100, 9_000)
    await seller.order("SELL", 5, 10_000)
    await seller.order("SELL", 5, 10_600)     # 6% above the touch: outside the 5% protection band
    o = await buyer.order("BUY", 10, order_type="MARKET")
    assert o["filled_qty"] == 5 and o["status"] == "CANCELLED"
    book = (await env.client.get("/api/instruments/NOVR/book")).json()
    assert book["best_ask"] == 10_600
    await env.assert_consistent()


async def test_market_order_without_liquidity_is_rejected(env):
    u = await env.user()
    r = await u.order("BUY", 5, order_type="MARKET", expect=422)
    assert r["error"]["code"] == "NO_LIQUIDITY"


@pytest.mark.parametrize("body,code", [
    ({"side": "BUY", "order_type": "LIMIT", "qty": 0, "price_cents": 100}, "VALIDATION_ERROR"),
    ({"side": "BUY", "order_type": "LIMIT", "qty": -3, "price_cents": 100}, "VALIDATION_ERROR"),
    ({"side": "BUY", "order_type": "LIMIT", "qty": 1_000_001, "price_cents": 100}, "VALIDATION_ERROR"),
    ({"side": "BUY", "order_type": "LIMIT", "qty": 1, "price_cents": 0}, "VALIDATION_ERROR"),
    ({"side": "BUY", "order_type": "LIMIT", "qty": 1}, "INVALID_PRICE"),
    ({"side": "BUY", "order_type": "MARKET", "qty": 1, "price_cents": 100}, "INVALID_PRICE"),
    ({"side": "HOLD", "order_type": "LIMIT", "qty": 1, "price_cents": 100}, "VALIDATION_ERROR"),
    ({"side": "BUY", "order_type": "LIMIT", "qty": 1.5, "price_cents": 100}, "VALIDATION_ERROR"),
    ({"side": "BUY", "order_type": "LIMIT", "qty": 1, "price_cents": 100.5}, "VALIDATION_ERROR"),
])
async def test_invalid_orders_rejected(env, body, code):
    u = await env.user()
    r = await env.client.post("/api/orders", json={"symbol": "NOVR", **body}, headers=u.h)
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == code
    assert (await u.account())["cash_locked"] == 0


async def test_unknown_symbol(env):
    u = await env.user()
    r = await u.order("BUY", 1, 100, symbol="FAKE", expect=404)
    assert r["error"]["code"] == "UNKNOWN_SYMBOL"


async def test_insufficient_funds_and_shares(env):
    u = await env.user()
    r = await u.order("BUY", 1_000, 10_001, expect=422)   # 10,001,000 cents > 10,000,000
    assert r["error"]["code"] == "INSUFFICIENT_FUNDS"
    r = await u.order("SELL", 1, 10_000, expect=422)
    assert r["error"]["code"] == "INSUFFICIENT_SHARES"
    acct = await u.account()
    assert acct["cash_available"] == CASH and acct["cash_locked"] == 0
    ok = await u.order("BUY", 1_000, 10_000)              # exactly all cash is allowed
    assert ok["status"] == "OPEN"
    assert (await u.account())["cash_available"] == 0
    await env.assert_consistent()


async def test_idempotent_retry_returns_same_order(env):
    u = await env.user()
    first = await u.order("BUY", 3, 9_000, client_order_id="abc-123")
    r = await env.client.post("/api/orders", headers={**u.h, "Idempotency-Key": "abc-123"},
                              json={"symbol": "NOVR", "side": "BUY", "order_type": "LIMIT", "qty": 3,
                                    "price_cents": 9_000})
    assert r.status_code == 200 and r.headers["idempotent-replay"] == "true"
    assert r.json()["id"] == first["id"]
    orders = await u.get("/api/orders")
    assert len(orders) == 1
    assert (await u.account())["cash_locked"] == 27_000   # reserved once, not twice
    await env.assert_consistent()


async def test_self_trade_prevention_cancels_own_resting_order(env):
    u, other = await env.user(), await env.user()
    await env.grant_shares(u, "NOVR", 10, 9_000)
    await env.grant_shares(other, "NOVR", 10, 9_000)
    mine = await u.order("SELL", 5, 10_000)
    theirs = await other.order("SELL", 5, 10_000)
    b = await u.order("BUY", 5, 10_000)
    assert b["status"] == "FILLED"
    assert (await u.get(f"/api/orders/{mine['id']}"))["status"] == "CANCELLED"
    assert (await other.get(f"/api/orders/{theirs['id']}"))["status"] == "FILLED"
    pf = await u.portfolio()
    assert pf["holdings"][0]["qty_locked"] == 0 and pf["holdings"][0]["qty"] == 15
    await env.assert_consistent()


async def test_portfolio_average_cost_and_pnl(env):
    trader, mm = await env.user(), await env.user()
    await env.grant_shares(mm, "NOVR", 1_000, 10_000)
    await mm.order("SELL", 10, 10_000)
    await trader.order("BUY", 10, 10_000)
    await mm.order("SELL", 10, 11_000)
    await trader.order("BUY", 10, 11_000)
    pf = await trader.portfolio()
    h = pf["holdings"][0]
    assert h["qty"] == 20 and h["cost_basis"] == 210_000          # avg 105.00
    # mm now bids 120.00 for 5 shares; trader sells 5 at a profit of 15.00 each
    await mm.order("BUY", 5, 12_000)
    await trader.order("SELL", 5, 12_000)
    pf = await trader.portfolio()
    h = pf["holdings"][0]
    assert h["qty"] == 15 and h["cost_basis"] == 157_500
    assert h["realized_pnl"] == 5 * 12_000 - 52_500
    assert h["last_price"] == 12_000
    assert h["unrealized_pnl"] == 15 * 12_000 - 157_500
    assert pf["total_value"] == pf["cash_total"] + 15 * 12_000
    await env.assert_consistent()


async def test_ledger_reconciles_to_balance(env):
    seller, buyer = await env.user(), await env.user()
    await env.grant_shares(seller, "NOVR", 50, 9_000)
    await seller.order("SELL", 7, 10_000)
    o = await buyer.order("BUY", 12, 10_100)
    await buyer.cancel(o["id"])
    led = await buyer.get("/api/account/ledger")
    acct = await buyer.account()
    assert sum(e["cash_delta"] for e in led) == acct["cash_available"]
    assert sum(e["locked_delta"] for e in led) == acct["cash_locked"]
    assert led[0]["cash_after"] == acct["cash_available"]
    kinds = {e["kind"] for e in led}
    assert {"DEPOSIT", "BUY_RESERVE", "TRADE_BUY", "BUY_RELEASE"} <= kinds


async def test_order_listing_filters(env):
    u = await env.user()
    a = await u.order("BUY", 1, 5_000)
    b = await u.order("BUY", 1, 5_001, symbol="QBTX")
    await u.cancel(a["id"])
    open_ = await u.get("/api/orders?status=open")
    closed = await u.get("/api/orders?status=closed")
    assert [o["id"] for o in open_] == [b["id"]]
    assert [o["id"] for o in closed] == [a["id"]]
    assert [o["id"] for o in await u.get("/api/orders?symbol=qbtx")] == [b["id"]]
    mine = await u.get("/api/trades/me")
    assert mine == []


async def test_order_rate_limit():
    from tests.conftest import Env, running_app, truncate

    truncate()
    async with running_app(order_rate_per_sec=1, order_burst=3) as (app, client):
        env = Env(app, client)
        u = await env.user()
        codes = []
        for i in range(5):
            r = await client.post("/api/orders", headers=u.h, json={
                "symbol": "NOVR", "side": "BUY", "order_type": "LIMIT", "qty": 1, "price_cents": 100 + i})
            codes.append(r.status_code)
        assert codes[:3] == [201, 201, 201] and 429 in codes[3:]
