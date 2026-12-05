# Benchmarks

Two layers are measured separately, because they differ by about five orders of magnitude:

1. **Matching engine alone** (C++ harness, `engine/bench/engine_bench.cpp`)
2. **Full order path over HTTP** (API → Postgres reserve → C++ match → Postgres settle), `backend/loadtest/run_load.py`

All numbers below were measured on 2026-12-05 on a cloud Linux VM: Intel Xeon @ 2.30 GHz, 4 vCPUs (shared), 15 GB RAM, GCC 13.3, `-O3` Release build. A shared VM is noisy; re-run on your own machine and expect different absolute numbers. The raw output is in `reports/benchmark.json` / `reports/benchmark.md` and `reports/loadtest_*users.json`.

## 1. Matching engine

### How to reproduce

```bash
cmake -S engine -B engine/build -DCMAKE_BUILD_TYPE=Release
cmake --build engine/build
./engine/build/tradecore_bench --repeat 5 --out reports/benchmark.json
```

### Methodology

* Every scenario pre-generates its operations from a **fixed seed**, so RNG cost is excluded and every run replays the same order flow.
* **Throughput pass:** all operations back to back on a fresh book; ops/sec = operations / wall time.
* **Latency pass:** the same operations on another fresh book, timing each call with `std::chrono::steady_clock`. The timer itself adds roughly 20-40 ns per call, which is included in the reported numbers.
* Each scenario runs once as an **unmeasured warm-up**, then 5 times; the **median** run (by throughput) is reported.
* Memory is the process resident set size (RSS) from `/proc/self/statm` right after the scenario. RSS includes the pre-generated operation vectors, so it overstates the book's own footprint.

Scenarios:

* `mixed_flow_N`: N operations around a slowly drifting mid price: ~65% limit orders within ±20 ticks (about half cross), ~25% cancels of live orders, ~10% market orders.
* `add_then_cancel_N`: N non-crossing limit orders spread over 1,000 price levels per side, then all N cancelled in random order (2N operations). Exercises deep books and O(1) cancel.
* `exchange_parallel_Tt`: T threads, each trading its own symbol through the thread-safe `Exchange` (250k ops per thread).
* `exchange_contended_1sym_4t`: 4 threads all trading the **same** symbol.

### Results (median of 5)

| scenario | ops | ops/sec | mean ns | p50 ns | p95 ns | p99 ns | p99.9 ns | trades | RSS MB |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| mixed_flow_10000 | 10000 | 12438058 | 116 | 90 | 199 | 277 | 433 | 5316 | 4.7 |
| mixed_flow_100000 | 100000 | 12522255 | 108 | 91 | 199 | 280 | 431 | 55772 | 11.0 |
| mixed_flow_1000000 | 1000000 | 10137431 | 137 | 108 | 275 | 400 | 602 | 601534 | 70.6 |
| add_then_cancel_10000 | 20000 | 12039258 | 120 | 108 | 179 | 223 | 343 | 0 | 17.2 |
| add_then_cancel_100000 | 200000 | 9500569 | 164 | 135 | 249 | 327 | 528 | 0 | 27.9 |
| add_then_cancel_1000000 | 2000000 | 4872005 | 324 | 214 | 686 | 863 | 1326 | 0 | 228.7 |
| exchange_parallel_1t | 250000 | 8887521 | - | - | - | - | - | 149913 | 107.3 |
| exchange_parallel_2t | 500000 | 18363694 | - | - | - | - | - | 295692 | 110.3 |
| exchange_parallel_4t | 1000000 | 21072612 | - | - | - | - | - | 579606 | 124.9 |
| exchange_contended_1sym_4t | 1000000 | 1261805 | - | - | - | - | - | 611166 | 125.3 |

### What the numbers say

* **Order of magnitude:** ~10 million operations per second on one core for realistic mixed flow, with p99 under half a microsecond.
* **Growth with book size:** `add_then_cancel` slows from 120 ns to 324 ns mean as the book grows from 10k to 1M resting orders. The `std::map` levels are only O(log P) with P ≤ 2,000 here, so the main cause is memory: a 1M-order book no longer fits in CPU caches, and every `unordered_map` lookup and list unlink becomes a cache miss.
* **Multiple symbols scale** (1 → 2 → 4 threads: 8.9M → 18.4M → 21.1M ops/s). Four vCPUs on a shared VM are likely two physical cores with hyper-threads, which is a plausible reason the 4-thread step is small; this was not verified.
* **One hot symbol does not scale:** four threads on one book reach 1.26M ops/s, about 7× slower than one thread alone, because the per-book mutex makes the cores take turns and the lock's cache line moves between them. This is the expected cost of the single-writer-per-book design.

### Two bottlenecks found and fixed with this harness

Both were measured during development on the same VM (`--repeat 3`, 250k ops per thread; rows A and B were measured before the warm-up run was added to the harness, so compare their shape rather than single numbers):

| Version | 1 thread | 2 threads | 4 threads |
|---|---:|---:|---:|
| A. `std::shared_mutex` for symbol lookup + one atomic `fetch_add` per trade id | 9.3M | 8.3M | 5.6M |
| B. Copy-on-write symbol table (lock-free lookup), atomic per trade | 8.8M | 8.9M | 8.4M |
| C. B + trade ids reserved in blocks of 1,024 per book (current) | 8.9M | 18.4M | 21.1M |

* In **A**, every lookup took a `shared_lock`, which *writes* the reader count. All threads wrote the same cache line, so adding threads made the program slower.
* In **B**, lookup is a plain atomic pointer load of an immutable table. Throughput stopped falling but still did not scale: every trade still did a `fetch_add` on one shared counter.
* In **C**, each book takes a block of 1,024 ids at a time and numbers its trades locally. Ids stay unique, but are only increasing within a book, and there are gaps after restarts (the backend sets the next id to `max(persisted) + 1` on recovery).

### Possible further optimisations

* Replace `std::map` price levels with a flat array indexed by price tick within a band around the mid (O(1) level access, far better cache locality).
* Replace `std::unordered_map<OrderId, OrderNode*>` with an open-addressing hash map or a dense vector if order ids are sequential.
* Avoid allocating a `std::vector<Trade>` per order (reuse a per-book buffer).
* For one hot symbol: feed orders through a single-producer/single-consumer ring buffer to one matching thread (LMAX style) instead of a mutex.

## 2. Full order path (HTTP + PostgreSQL)

### How to reproduce

```bash
# API with rate limits raised for the test, simulator on, Postgres local
ORDER_RATE_PER_SEC=100000 ORDER_BURST=100000 AUTH_RATE_PER_MIN=100000 \
  uvicorn app.main:app --port 8002          # from backend/
python loadtest/run_load.py --base http://localhost:8002 --users 10 --orders 40
python loadtest/run_load.py --base http://localhost:8002 --users 50 --orders 40
```

Each simulated user sends 40 orders back to back (70% limit, 30% market, random symbols, seeded), all users concurrently. Environment: one uvicorn worker, PostgreSQL 16 in Docker on the same VM, market simulator running at the same time.

### Results

| concurrent users | requests | orders/s | mean ms | p50 ms | p95 ms | p99 ms | non-2xx | audit |
|---:|---:|---:|---:|---:|---:|---:|---|---|
| 10 | 400 | 118.1 | 81.6 | 73.5 | 144.8 | 156.0 | 1 × 422 | pass |
| 50 | 2,000 | 115.5 | 401.9 | 269.6 | 1,174.5 | 1,458.2 | 6 × 422 | pass |

The 422s are business rejections (for example `NO_LIQUIDITY` for a market order when one side of a book was briefly empty). After both runs the consistency audit passed: cash and shares conserved, locked balances equal open orders, engine books equal the database.

### What the numbers say

* Throughput is flat at ~115-118 orders/s from 10 to 50 users, so the service is saturated and extra users only queue (latency grows ~5×).
* The engine is not the bottleneck. At ~10M ops/s it spends about 0.1 µs per order, while the full path averages ~8.5 ms of service time per order (1 / 118 per second). Matching is roughly 0.001% of the time.
* The time goes to Python and PostgreSQL: two transactions per order with about a dozen statements, row locks, and JSON handling, all on one event loop in one process.

### How to make the full path faster

* Batch settlement: settle several orders of one symbol in one transaction (group commit).
* Use fewer round trips: one stored procedure or a single CTE per settlement.
* Run settlement for different symbols on several connections in parallel (already possible: per-symbol locks), and move JSON encoding to `orjson`.
* Shard symbols across processes (each process owns a set of order books) behind a router.
