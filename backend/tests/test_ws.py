"""WebSocket updates, using Starlette's TestClient (runs the real app)."""

from __future__ import annotations

from starlette.testclient import TestClient

from app.main import create_app
from tests.conftest import make_settings, truncate


def _register(client, name):
    r = client.post("/api/auth/register", json={"username": name, "password": "password123"})
    return r.json()["user"]["id"], {"Authorization": f"Bearer {r.json()['access_token']}"}


def _grant(client, uid, qty):
    import asyncio

    from sqlalchemy import text

    async def go():
        async with client.app.state.db.begin() as c:
            await c.execute(text("INSERT INTO positions (user_id, symbol, qty_available, cost_basis) "
                                 "VALUES (:u, 'NOVR', :q, 0)"), {"u": uid, "q": qty})
            await c.execute(text("INSERT INTO ledger_entries (user_id, kind, symbol, qty_delta, cash_after) "
                                 "VALUES (:u, 'SHARE_GRANT', 'NOVR', :q, 0)"), {"u": uid, "q": qty})
    client.portal.call(go) if hasattr(client, "portal") and client.portal else asyncio.run(go())


def _until(ws, pred, limit=50):
    for _ in range(limit):
        m = ws.receive_json()
        if pred(m):
            return m
    raise AssertionError("expected message not received")


def test_websocket_book_trades_and_user_channels():
    truncate()
    app = create_app(make_settings())
    with TestClient(app) as client:
        seller_id, seller_h = _register(client, "wsseller")
        buyer_id, buyer_h = _register(client, "wsbuyer")
        _grant(client, seller_id, 50)
        token = buyer_h["Authorization"].split()[1]
        with client.websocket_connect(f"/ws?token={token}") as ws:
            hello = ws.receive_json()
            assert hello["data"]["authenticated"] is True and hello["data"]["simulated"] is True
            ws.send_json({"op": "subscribe", "channels": ["book:NOVR", "trades:NOVR", "user", "ticker"]})
            snap = _until(ws, lambda m: m["channel"] == "book:NOVR")
            assert snap["data"]["bids"] == []

            client.post("/api/orders", headers=seller_h, json={"symbol": "NOVR", "side": "SELL",
                        "order_type": "LIMIT", "qty": 5, "price_cents": 10_000})
            book = _until(ws, lambda m: m["channel"] == "book:NOVR" and m["data"]["asks"])
            assert book["data"]["best_ask"] == 10_000

            client.post("/api/orders", headers=buyer_h, json={"symbol": "NOVR", "side": "BUY",
                        "order_type": "LIMIT", "qty": 2, "price_cents": 10_000})
            trade = _until(ws, lambda m: m["channel"] == "trades:NOVR")
            assert trade["data"]["price"] == 10_000 and trade["data"]["qty"] == 2
            fill = _until(ws, lambda m: m["channel"] == "user" and m.get("type") == "fill")
            assert fill["data"]["side"] == "BUY" and fill["data"]["qty"] == 2
            ticker = _until(ws, lambda m: m["channel"] == "ticker")
            assert any(t["symbol"] == "NOVR" for t in ticker["data"])


def test_websocket_rejects_bad_token():
    truncate()
    app = create_app(make_settings())
    with TestClient(app) as client:
        try:
            with client.websocket_connect("/ws?token=garbage") as ws:
                ws.receive_json()
            raise AssertionError("should not connect")
        except Exception as exc:  # starlette raises WebSocketDisconnect with code 4401
            assert "4401" in repr(exc) or getattr(exc, "code", None) == 4401
