"""Tests for the pybind11 module (run after `pip install ./engine`)."""

from __future__ import annotations

import random
import threading

import pytest

te = pytest.importorskip("tradecore_engine")
B, S = te.Side.BUY, te.Side.SELL
L, M = te.OrderType.LIMIT, te.OrderType.MARKET


def make(*symbols):
    ex = te.Exchange()
    for s in symbols:
        assert ex.add_symbol(s)
    return ex


def test_limit_match_and_snapshot():
    ex = make("NOVR")
    assert ex.submit("NOVR", 1, 10, S, L, 10_050, 10).status == te.OrderStatus.NEW
    r = ex.submit("NOVR", 2, 11, B, L, 10_100, 4)
    assert r.status == te.OrderStatus.FILLED
    assert [(t.price, t.qty, t.buyer, t.seller) for t in r.trades] == [(10_050, 4, 11, 10)]
    snap = ex.snapshot("NOVR", 5)
    assert snap.best_ask == 10_050 and snap.best_bid is None
    assert [(lv.price, lv.qty, lv.orders) for lv in snap.asks] == [(10_050, 6, 1)]


def test_enums_and_rejections():
    ex = make("A")
    r = ex.submit("A", 1, 1, B, L, 100, 0)
    assert r.status == te.OrderStatus.REJECTED and r.reject_reason == te.RejectReason.INVALID_QUANTITY
    r = ex.submit("Z", 2, 1, B, L, 100, 1)
    assert r.reject_reason == te.RejectReason.UNKNOWN_SYMBOL
    r = ex.submit("A", 3, 1, B, M, 0, 5, te.TimeInForce.IOC)
    assert r.status == te.OrderStatus.CANCELLED and r.reject_reason == te.RejectReason.NO_LIQUIDITY
    assert te.MAX_QTY == 1_000_000 and te.MAX_PRICE == 100_000_000


def test_cancel_and_restore_roundtrip():
    ex = make("A")
    ex.submit("A", 1, 1, B, L, 99, 10)
    ex.submit("A", 2, 2, B, L, 99, 5)
    c = ex.cancel("A", 1)
    assert c.ok and c.cancelled_qty == 10
    assert not ex.cancel("A", 1).ok
    ex.reset_symbol("A")
    assert ex.orders("A") == []
    assert ex.restore("A", 7, 1, B, 99, 3, 10).status == te.OrderStatus.PARTIALLY_FILLED
    o = ex.find("A", 7)
    assert o.remaining_qty == 3 and o.original_qty == 10
    assert ex.check_invariants("A")


def test_threads_matching_different_symbols_in_parallel():
    """The GIL is released inside submit(); several Python threads drive the
    engine at once. Invariants and quantity conservation must hold."""
    syms = ["A", "B", "C", "D"]
    ex = make(*syms)
    filled = {s: 0 for s in syms}
    submitted = {s: 0 for s in syms}
    stp = {s: 0 for s in syms}

    def worker(sym, seed):
        rng = random.Random(seed)
        for i in range(20_000):
            q = rng.randint(1, 30)
            r = ex.submit(sym, seed * 1_000_000 + i + 1, rng.randint(1, 50), rng.choice([B, S]), L,
                          1000 + rng.randint(-10, 10), q)
            submitted[sym] += q
            filled[sym] += 2 * sum(t.qty for t in r.trades)  # both sides of each trade
            stp[sym] += sum(r.self_trade_cancelled_qty)

    threads = [threading.Thread(target=worker, args=(s, i + 1)) for i, s in enumerate(syms)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for s in syms:
        assert ex.check_invariants(s)
        resting = sum(o.remaining_qty for o in ex.orders(s))
        # Every submitted share is filled, still resting, or was cancelled by
        # self-trade prevention: nothing is lost or created.
        assert filled[s] + resting + stp[s] == submitted[s]
