"""In-process WebSocket pub/sub hub.

Channels:
  ticker          all instruments' last price / change / volume (1 s cadence)
  book:<SYM>      order book depth snapshots (coalesced, at most every 250 ms)
  trades:<SYM>    every public trade, pushed right after settlement commits
  user            the connected user's own order updates and fills

Each connection gets a bounded queue and its own sender task, so one slow
browser can never block the matching path: when its queue is full the oldest
message is dropped (book/ticker messages are snapshots, so dropping stale
ones is safe).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import defaultdict
from typing import Any

from fastapi import WebSocket

logger = logging.getLogger("tradecore.ws")


class Connection:
    def __init__(self, ws: WebSocket, user_id: int | None, maxsize: int = 256) -> None:
        self.ws = ws
        self.user_id = user_id
        self.queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=maxsize)
        self.channels: set[str] = set()
        self.dropped = 0

    def offer(self, msg: dict[str, Any]) -> None:
        if self.queue.full():
            with contextlib.suppress(asyncio.QueueEmpty):
                self.queue.get_nowait()
                self.dropped += 1
        self.queue.put_nowait(msg)

    async def sender(self) -> None:
        while True:
            msg = await self.queue.get()
            await self.ws.send_json(msg)


class Hub:
    def __init__(self) -> None:
        self._subs: dict[str, set[Connection]] = defaultdict(set)
        self._user_conns: dict[int, set[Connection]] = defaultdict(set)

    @property
    def connection_count(self) -> int:
        conns: set[Connection] = set()
        for s in self._subs.values():
            conns |= s
        for s in self._user_conns.values():
            conns |= s
        return len(conns)

    def subscribe(self, conn: Connection, channel: str) -> None:
        if channel == "user":
            if conn.user_id is not None:
                self._user_conns[conn.user_id].add(conn)
                conn.channels.add(channel)
            return
        self._subs[channel].add(conn)
        conn.channels.add(channel)

    def unsubscribe(self, conn: Connection, channel: str) -> None:
        if channel == "user" and conn.user_id is not None:
            self._user_conns[conn.user_id].discard(conn)
        else:
            self._subs[channel].discard(conn)
        conn.channels.discard(channel)

    def drop(self, conn: Connection) -> None:
        for ch in list(conn.channels):
            self.unsubscribe(conn, ch)

    def has_subscribers(self, channel: str) -> bool:
        return bool(self._subs.get(channel))

    def publish(self, channel: str, data: Any) -> None:
        subs = self._subs.get(channel)
        if not subs:
            return
        msg = {"channel": channel, "data": data}
        for c in list(subs):
            c.offer(msg)

    def publish_user(self, user_id: int, kind: str, data: Any) -> None:
        conns = self._user_conns.get(user_id)
        if not conns:
            return
        msg = {"channel": "user", "type": kind, "data": data}
        for c in list(conns):
            c.offer(msg)
