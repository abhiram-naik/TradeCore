"""Consistency audit: checks the invariants the trading core must never break.

Exposed at GET /api/system/audit and used heavily by the test-suite.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.services.engine_gateway import EngineGateway

CHECKS: list[tuple[str, str]] = [
    ("cash_conserved",
     """SELECT (SELECT COALESCE(SUM(cash_available + cash_locked), 0) FROM accounts) AS actual,
               (SELECT COALESCE(SUM(cash_delta), 0) FROM ledger_entries WHERE kind = 'DEPOSIT') AS expected"""),
    ("shares_conserved",
     """SELECT i.symbol,
               (SELECT COALESCE(SUM(qty_available + qty_locked), 0) FROM positions p WHERE p.symbol = i.symbol)
                 AS actual,
               (SELECT COALESCE(SUM(qty_delta), 0) FROM ledger_entries l
                 WHERE l.kind = 'SHARE_GRANT' AND l.symbol = i.symbol) AS expected
        FROM instruments i"""),
    ("locked_cash_matches_open_buys",
     """SELECT a.user_id, a.cash_locked AS actual, COALESCE(o.s, 0) AS expected
        FROM accounts a LEFT JOIN (
            SELECT user_id, SUM(reserved_cash) AS s FROM orders
            WHERE status IN ('PENDING', 'OPEN', 'PARTIALLY_FILLED') AND side = 'BUY' GROUP BY user_id) o
          ON o.user_id = a.user_id"""),
    ("locked_shares_match_open_sells",
     """SELECT p.user_id, p.symbol, p.qty_locked AS actual, COALESCE(o.s, 0) AS expected
        FROM positions p LEFT JOIN (
            SELECT user_id, symbol, SUM(qty - filled_qty) AS s FROM orders
            WHERE status IN ('PENDING', 'OPEN', 'PARTIALLY_FILLED') AND side = 'SELL' GROUP BY user_id, symbol) o
          ON o.user_id = p.user_id AND o.symbol = p.symbol"""),
    ("order_fills_match_trades",
     """SELECT o.id, o.filled_qty AS actual,
               COALESCE((SELECT SUM(qty) FROM trades t WHERE t.buy_order_id = o.id), 0)
             + COALESCE((SELECT SUM(qty) FROM trades t WHERE t.sell_order_id = o.id), 0) AS expected
        FROM orders o JOIN users u ON u.id = o.user_id
        WHERE NOT u.is_bot AND o.updated_at > now() - interval '7 days'"""),
    ("no_negative_balances",
     """SELECT user_id, LEAST(cash_available, cash_locked) AS actual, 0 AS expected FROM accounts
        WHERE cash_available < 0 OR cash_locked < 0"""),
]


async def run_audit(db: AsyncEngine, gw: EngineGateway) -> dict[str, Any]:
    results: dict[str, Any] = {}
    async with db.connect() as conn:
        for name, sql in CHECKS:
            rows = (await conn.execute(text(sql))).all()
            bad = [dict(r._mapping) for r in rows if r.actual != r.expected]
            results[name] = {"ok": not bad, "violations": bad[:20]}
    # Compare each symbol's in-memory book with the database while holding that
    # symbol's lock, so we never observe an order between "matched" and "settled".
    mismatches = []
    for symbol in sorted(gw.locks):
        async with gw.locks[symbol]:
            async with db.connect() as conn:
                rows = (await conn.execute(text(
                    "SELECT id, qty - filled_qty AS remaining FROM orders "
                    "WHERE symbol = :s AND status IN ('OPEN', 'PARTIALLY_FILLED')"), {"s": symbol})).all()
            expected = {r.id: r.remaining for r in rows}
            actual = gw.resting(symbol)
            ok_inv = gw.invariants_ok(symbol)
        if actual != expected:
            diff = {k for k in set(actual) | set(expected) if actual.get(k) != expected.get(k)}
            mismatches.append({"symbol": symbol, "order_ids": sorted(diff)[:20]})
        if not ok_inv:
            mismatches.append({"symbol": symbol, "engine_invariants": False})
    results["engine_matches_database"] = {"ok": not mismatches, "violations": mismatches}
    return {"ok": all(v["ok"] for v in results.values()), "checks": results}
