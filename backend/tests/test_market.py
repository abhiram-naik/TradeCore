async def test_instruments_are_flagged_simulated(env):
    r = (await env.client.get("/api/instruments")).json()
    assert r["simulated"] is True
    syms = {i["symbol"] for i in r["instruments"]}
    assert {"NOVR", "QBTX", "HLXB", "ORBF", "VRDE", "LUMS"} == syms
    assert (await env.client.get("/api/instruments/nope")).status_code == 404


async def test_book_depth_spread_and_ticker(env):
    s, b = await env.user(), await env.user()
    await env.grant_shares(s, "HLXB", 100, 4_000)
    await s.order("SELL", 5, 4_200, symbol="HLXB")
    await s.order("SELL", 7, 4_200, symbol="HLXB")
    await s.order("SELL", 3, 4_250, symbol="HLXB")
    await b.order("BUY", 4, 4_100, symbol="HLXB")
    book = (await env.client.get("/api/instruments/HLXB/book?depth=5")).json()
    assert book["best_bid"] == 4_100 and book["best_ask"] == 4_200 and book["spread"] == 100
    assert book["asks"][0] == {"price": 4_200, "qty": 12, "orders": 2}
    await b.order("BUY", 2, 4_200, symbol="HLXB")
    env.svc.market._stats_at = 0
    t = (await env.client.get("/api/instruments/HLXB")).json()
    assert t["last_price"] == 4_200 and t["volume_24h"] == 2 and t["trades_24h"] == 1


async def test_candles(env):
    s, b = await env.user(), await env.user()
    await env.grant_shares(s, "VRDE", 100, 2_700)
    for px in (2_700, 2_750, 2_690, 2_720):
        await s.order("SELL", 1, px, symbol="VRDE")
        await b.order("BUY", 1, px, symbol="VRDE")
    c = (await env.client.get("/api/instruments/VRDE/candles?interval=1m&limit=10")).json()
    assert len(c) >= 1
    last = c[-1]
    assert last["high"] == 2_750 and last["low"] == 2_690 and last["close"] == 2_720
    assert sum(x["volume"] for x in c) == 4
    assert (await env.client.get("/api/instruments/VRDE/candles?interval=7m")).status_code == 422


async def test_my_trades(env):
    s, b = await env.user(), await env.user()
    await env.grant_shares(s, "NOVR", 10, 9_000)
    await s.order("SELL", 3, 10_000)
    await b.order("BUY", 3, 10_000)
    mine = await b.get("/api/trades/me")
    assert len(mine) == 1 and mine[0]["side"] == "BUY" and mine[0]["is_taker"] and mine[0]["notional"] == 30_000
    theirs = await s.get("/api/trades/me")
    assert theirs[0]["side"] == "SELL" and not theirs[0]["is_taker"]


async def test_status_endpoint(env):
    r = (await env.client.get("/api/system/status")).json()
    assert "C++" in r["engine"] and r["halted"] == []
