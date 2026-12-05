"""Reproducible HTTP load test for the full order path
(API -> Postgres reserve -> C++ match -> Postgres settle).

    python loadtest/run_load.py --base http://localhost:8000 --users 20 --orders 50

Creates N demo users, gives each a mix of limit/market orders on random
symbols (seeded RNG), fires them concurrently, and reports throughput and
end-to-end latency percentiles plus the consistency audit result. The
numbers depend heavily on the machine and on where Postgres runs; always
publish them together with the command and environment used.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import statistics
import time

import httpx

SYMBOLS = ["NOVR", "QBTX", "HLXB", "ORBF", "VRDE", "LUMS"]


def pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    return s[min(len(s) - 1, int(p * (len(s) - 1)))]


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:8000")
    ap.add_argument("--users", type=int, default=20)
    ap.add_argument("--orders", type=int, default=50, help="orders per user")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", default=None, help="write JSON results here")
    args = ap.parse_args()
    rng = random.Random(args.seed)

    async with httpx.AsyncClient(base_url=args.base, timeout=30) as c:
        tickers = {t["symbol"]: t for t in (await c.get("/api/instruments")).json()["instruments"]}
        tokens = []
        for _ in range(args.users):
            r = await c.post("/api/auth/demo")
            r.raise_for_status()
            tokens.append(r.json()["access_token"])

        latencies: list[float] = []
        codes: dict[int, int] = {}

        async def user(token: str, seed: int) -> None:
            r_ = random.Random(seed)
            h = {"Authorization": f"Bearer {token}"}
            for i in range(args.orders):
                sym = r_.choice(SYMBOLS)
                ref = tickers[sym]["last_price"]
                if r_.random() < 0.3:
                    body = {"symbol": sym, "side": "BUY", "order_type": "MARKET", "qty": r_.randint(1, 5)}
                else:
                    body = {"symbol": sym, "side": "BUY", "order_type": "LIMIT", "qty": r_.randint(1, 5),
                            "price_cents": int(ref * r_.uniform(0.97, 1.01))}
                t0 = time.perf_counter()
                resp = await c.post("/api/orders", json=body, headers={**h, "Idempotency-Key": f"lt-{seed}-{i}"})
                latencies.append((time.perf_counter() - t0) * 1000)
                codes[resp.status_code] = codes.get(resp.status_code, 0) + 1

        t_start = time.perf_counter()
        await asyncio.gather(*(user(t, rng.randint(0, 10**9)) for t in tokens))
        elapsed = time.perf_counter() - t_start
        audit = (await c.get("/api/system/audit")).json()

    result = {
        "users": args.users, "orders_per_user": args.orders, "total_requests": len(latencies),
        "elapsed_s": round(elapsed, 2), "orders_per_s": round(len(latencies) / elapsed, 1),
        "latency_ms": {"mean": round(statistics.fmean(latencies), 1), "p50": round(pct(latencies, 0.5), 1),
                       "p95": round(pct(latencies, 0.95), 1), "p99": round(pct(latencies, 0.99), 1),
                       "max": round(max(latencies), 1)},
        "status_codes": codes, "audit_ok": audit["ok"],
    }
    print(json.dumps(result, indent=2))
    if args.out:
        with open(args.out, "w") as f:
            json.dump(result, f, indent=2)


if __name__ == "__main__":
    asyncio.run(main())
