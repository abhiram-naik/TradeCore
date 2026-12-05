"""WebSocket endpoint: /ws?token=<jwt optional>

Client -> server: {"op": "subscribe" | "unsubscribe", "channels": ["ticker", "book:NOVR", "trades:NOVR", "user"]}
Server -> client: {"channel": ..., "data": ...}  (user channel also has "type": "order" | "fill")
"""

from __future__ import annotations

import asyncio
import contextlib
import re

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.core.errors import Unauthorized
from app.core.security import decode_token
from app.services.hub import Connection

router = APIRouter()
CHANNEL_RE = re.compile(r"^(ticker|user|book:[A-Z]{1,8}|trades:[A-Z]{1,8})$")


@router.websocket("/ws")
async def websocket(ws: WebSocket) -> None:
    svc = ws.app.state.services
    user_id = None
    token = ws.query_params.get("token")
    if token:
        try:
            user_id = decode_token(token)
        except Unauthorized:
            await ws.close(code=4401)
            return
    await ws.accept()
    conn = Connection(ws, user_id)
    sender = asyncio.create_task(conn.sender())
    try:
        await ws.send_json({"channel": "system", "data": {"connected": True, "authenticated": user_id is not None,
                                                          "simulated": True}})
        while True:
            msg = await ws.receive_json()
            op = msg.get("op")
            chans = [c for c in msg.get("channels", []) if isinstance(c, str) and CHANNEL_RE.match(c)]
            for ch in chans:
                if op == "subscribe":
                    svc.hub.subscribe(conn, ch)
                    # Send an immediate snapshot so the client does not wait for the next tick.
                    if ch.startswith("book:") and ch[5:] in svc.market.instruments:
                        conn.offer({"channel": ch, "data": svc.market.book(ch[5:], 15)})
                    elif ch == "ticker":
                        conn.offer({"channel": "ticker", "data": svc.market.tickers()})
                elif op == "unsubscribe":
                    svc.hub.unsubscribe(conn, ch)
    except (WebSocketDisconnect, RuntimeError, ValueError):
        pass
    finally:
        svc.hub.drop(conn)
        sender.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await sender
