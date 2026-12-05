# TradeCore interview notes

A study guide for explaining this project. For each component: what it is, why it exists, the data structures and algorithms, complexity, key decisions, and questions an interviewer is likely to ask (with short answers).

**30-second pitch:** "TradeCore is a simulated stock exchange. The core is a C++20 limit order book with price-time priority, exposed to a FastAPI backend through pybind11. Every order is reserved, matched and settled using PostgreSQL transactions so balances can never go negative or be double-spent, and the system recovers its in-memory books from the database after any failure. A React terminal shows the live book, trades and portfolio over WebSockets. The engine does about 10 million orders a second on one core; the full HTTP path does about 115 a second, and I can explain exactly why."

---

## 1. The order book (C++)

**What:** one `OrderBook` per symbol holds resting limit orders and matches incoming orders.

**Why:** this is the heart of an exchange. It has to be correct (fairness rules) and fast (exchanges handle millions of messages per second).

**Data structures**

* `std::map<Price, PriceLevel, std::greater<>>` for bids (highest first) and `std::map<Price, PriceLevel, std::less<>>` for asks (lowest first). `begin()` is always the best price.
* Each `PriceLevel` is an **intrusive doubly linked list** of `OrderNode`s in arrival order (FIFO), plus a running total quantity and order count.
* `std::unordered_map<OrderId, OrderNode*>` index, so cancel can find an order without searching.
* `ObjectPool<OrderNode>`: nodes come from pre-allocated chunks with a free list, so creating and destroying orders does not call `malloc`/`free`.

**Complexity** (P = price levels on one side, N = resting orders, F = fills)

| Operation | Cost |
|---|---|
| best bid / ask | O(1) |
| add resting order | O(log P) |
| cancel | O(1) average, + O(log P) if the level becomes empty |
| match | O(F + L log P), L = levels consumed |
| memory | O(N + P) |

**Matching algorithm:** an incoming buy looks at the lowest ask level. While it has quantity left and the level's price is within its limit, it trades with the order at the head of that level's FIFO list, at the **resting order's price**. Fully filled resting orders are unlinked; an emptied level is erased and the next level is tried. Whatever is left of a GTC limit order rests at its own price; market and IOC remainders are cancelled.

**Key decisions**

* Integers for prices (cents) and quantities: exact, and integer compares are fast.
* The book is **single-threaded** by design: deterministic and lock-free on the hot path. Thread safety is added one level up (`Exchange`).
* Self-trade prevention ("cancel resting"): a user can never trade with themselves (wash trading).
* Market orders carry a protection price (±5% of the touch) so they cannot sweep an empty book at absurd prices, and so a buy's cash reservation is finite.

**Likely questions**

* *Why `std::map` and not a heap?* A heap gives the best price but not ordered iteration for depth snapshots, and deleting an arbitrary level is O(n). A balanced tree gives O(log P) everything plus ordered iteration.
* *Why not a `std::list` per level?* `std::list` would work, but an intrusive list lets the node store its own `prev/next/level` pointers, so cancel is O(1) given the node pointer from the hash map, with one allocation per order (from the pool) instead of two.
* *How would you make it faster?* Flat array of levels indexed by tick offset from the mid (O(1) level access, cache friendly); open-addressing hash map; reuse the trades buffer instead of allocating a `std::vector` per order.
* *What is price-time priority?* Best price first; among equal prices, earliest order first. Tested directly (`EqualPriceEarliestOrderFillsFirst`, `PartiallyFilledOrderKeepsItsTimePriority`).
* *Why does a partially filled order keep its place?* Its position in the FIFO list does not change; only its remaining quantity does. Cancel-and-replace would lose priority, which is how real exchanges work too.
* *How do you know it is correct?* 29 targeted unit tests plus a differential test: 5 seeds × 20,000 random operations compared step by step against a naive reference model that re-sorts the whole book each time. I also checked that the test catches bugs by deliberately breaking the execution price; it failed immediately.

## 2. The exchange and concurrency (C++)

**What:** `Exchange` owns one book per symbol and makes them safe to use from many threads.

**Design:** one `std::mutex` per book. Orders for different symbols run in parallel; orders for the same symbol are serialised (price-time priority needs a total order per book anyway).

**Two bottlenecks the benchmark found**

1. Symbol lookup used `std::shared_mutex`. Readers still *write* its internal counter, so all cores fought over one cache line and **4 threads were slower than 1**. Fix: a copy-on-write symbol table. Readers do one atomic pointer load of an immutable map; `add_symbol` copies the map under a writer mutex and publishes the new pointer; old tables are kept alive until shutdown so a reader never touches freed memory.
2. Trade ids came from one `std::atomic` with `fetch_add` per trade: same cache-line problem. Fix: each book reserves **blocks of 1,024 ids** with one atomic operation and numbers trades locally. Result: 4 symbols on 4 threads went from 5.6M to 21.1M ops/s.

**How thread safety is verified:** concurrency tests (8 threads, 40,000 operations, quantity conservation per order; a reader taking snapshots while writers trade; adding symbols while trading) run under **ThreadSanitizer** in CI, which reports any data race. I only claim thread safety for `Exchange`, not for `OrderBook` (documented as not thread-safe).

**Likely questions**

* *What is false sharing / cache-line bouncing?* Cores keep caches coherent per 64-byte line. If several cores write the same line, it keeps moving between them, which costs far more than the actual work.
* *Why not lock-free order books?* Much harder to get right and to test; real exchanges usually use a single writer thread per book (LMAX disruptor style) instead.
* *What happens with one very busy symbol?* It cannot use more than one core: 4 threads on one symbol give 1.26M ops/s. A single-producer/single-consumer queue into one matching thread would remove the lock handoff cost.
* *Is the memory ordering right for the symbol table?* The writer publishes with `memory_order_release`; readers load with `memory_order_acquire`, so a reader that sees the new pointer also sees the fully built map.

## 3. pybind11 integration

**What:** `bindings/module.cpp` builds a Python module `tradecore_engine` (via scikit-build-core, so `pip install ./engine` compiles it).

**Key points**

* Matching logic stays in C++; Python passes integers and enums.
* Every call that touches a book releases the GIL (`py::call_guard<py::gil_scoped_release>`), so Python threads can match different symbols in parallel. Results are converted to Python objects after the GIL is re-acquired.
* Tested from Python, including 4 Python threads trading at once with an exact quantity conservation check.

**Likely questions**

* *Why release the GIL?* Otherwise only one Python thread can be inside the engine at a time. It is safe because the C++ code does not touch Python objects while the GIL is released.
* *Why pybind11 instead of a separate C++ server?* In-process calls cost well under a microsecond instead of a network round trip, and deployment stays one container. The trade-off is that the API and the engine must scale together.

## 4. Order lifecycle and transactions (Python + PostgreSQL)

**The problem:** the engine is in memory, the money is in the database. Neither alone is enough: the engine decides who trades with whom; the database must never lose or create money.

**The flow** (all inside one `asyncio.Lock` per symbol):

1. **Transaction A, reserve:** `SELECT ... FOR UPDATE` on the account, move cash (buys) or shares (sells) to *locked*, insert the order as `PENDING`. Insufficient funds is detected here, so the engine never sees an unfunded order.
2. **Engine:** match.
3. **Transaction B, settle:** lock all involved accounts, then positions, then orders, each **sorted by key**. Insert trades; move money and shares; refund price improvement; update cost basis and realised P&L; set order statuses; write ledger entries.

**Why the per-symbol lock?** It makes the database apply fills in exactly the order the engine produced them, and prevents two orders of the same symbol interleaving between "matched" and "settled".

**Why lock in a fixed order?** Two transactions that lock the same rows in different orders can deadlock. A global order (accounts → positions → orders, each sorted) makes a cycle impossible.

**Preventing double execution and duplicates**

* `trades.engine_trade_id` is `UNIQUE`: the same execution can never be settled twice, even if transaction B is retried.
* Idempotency keys: `(user_id, client_order_id)` has a partial unique index. A retried request returns the original order (`200`, `Idempotent-Replay: true`). Ten concurrent identical requests create exactly one order (tested).

**Price improvement:** a buy limit at 105.00 that trades at 100.00 reserved 105 × qty; settlement takes 100 × qty from locked cash and returns 5 × qty to available. Tested.

**Average cost and realised P&L:** positions store total `cost_basis` (cents), not an average, so no rounding accumulates. Selling q of Q shares removes `cost_basis × q / Q` (integer division) from the basis and books `proceeds − that` as realised P&L.

**Failure handling**

* Connection errors in B are retried (the transaction rolled back, and the unique trade ids make a retry safe).
* If B still fails: the symbol is halted, the `PENDING` order is rejected and its reservation released, and the symbol's book is **rebuilt from the database** (reset, then re-insert open orders in id order, which is their time order). Then trading resumes. Tested by injecting failures.
* On startup the same recovery runs for every symbol, and any order stuck in `PENDING` (crash between A and B) is rejected and refunded. Tested by simulating a crash and a restart.

**Likely questions**

* *Why not one transaction around everything?* You could hold a database transaction open while matching, but the engine's state change cannot be rolled back by Postgres anyway. Two short transactions plus "rebuild from the DB on failure" is simpler and keeps row locks short.
* *What isolation level?* Default READ COMMITTED plus explicit `SELECT ... FOR UPDATE` row locks on exactly the rows being changed. `CHECK (cash_available >= 0)` constraints are a last line of defence.
* *What if the process dies mid-way?* The database is the source of truth. On restart, `PENDING` orders are rejected and refunded, open orders are reloaded into the engine in priority order, and the trade id counter is moved past the highest persisted id.
* *How do you prove balances are consistent?* `GET /api/system/audit` checks seven invariants (cash conserved, shares conserved, locked cash = reserved cash of open buys, locked shares = open sells, fills = trades, no negatives, engine book = database). Every backend test ends by asserting it passes. The engine-vs-database comparison takes each symbol's lock so it never sees an order between matched and settled.

## 5. Database design

* Tables: `users`, `accounts`, `instruments`, `positions`, `orders`, `trades`, `ledger_entries`. Foreign keys everywhere; `ON DELETE CASCADE` only for user-owned data.
* Money and quantities are `BIGINT`. Largest notional allowed is 1,000,000.00 × 1,000,000 shares = 10^14 cents, far below 9.2 × 10^18.
* Indexes chosen from queries: partial index on live orders for rebuilds; partial unique index for idempotency; `(symbol, executed_at DESC)` for charts and tickers; `(user_id, id DESC)` for keyset pagination of orders and the ledger.
* Migrations with Alembic (`alembic upgrade head` runs on container start).
* The ledger is append-only: every cash movement with the balance after it. `SUM(cash_delta)` over a user's ledger equals their available cash (tested).

*Likely question: why a ledger if you have balances?* Balances say "what", the ledger says "why". It makes the account history auditable and lets you reconcile.

## 6. Real-time updates (WebSockets)

* One `/ws` endpoint; clients subscribe to `ticker`, `book:SYM`, `trades:SYM` and the private `user` channel (JWT in the query string).
* Events are published **after** the settlement commits, so a browser never shows a trade that was rolled back.
* Book updates are **coalesced**: a symbol is marked dirty and at most 4 snapshots per second are sent.
* Each connection has a bounded queue and its own sender task. If a browser is slow, the oldest messages are dropped; the exchange is never blocked by a client. (Book and ticker messages are snapshots, so dropping stale ones is safe.)

*Likely question: snapshots or deltas?* Snapshots of 15 levels are small and self-healing (a missed message does not corrupt the client). Deltas with sequence numbers scale better for deep books and are the usual next step.

## 7. Market simulator

* Three bot accounts trade through **the same `OrderService`** as users: a market maker quoting a 5-level ladder around a hidden fair value, a liquidity taker leaning toward the fair value, and a passive trader whose orders rest and expire.
* The fair value is a mean-reverting random walk (Ornstein-Uhlenbeck) around each fictional stock's reference price. Floats are used only for this hidden value; every order price is rounded to whole cents before it reaches the engine.
* Bot-vs-bot history older than `RETENTION_HOURS` is pruned so the free database tier does not fill up; trades involving humans are never pruned.

## 8. Frontend

* React 19 + TypeScript + Vite + Tailwind; Recharts for candlesticks (a custom bar shape draws wick and body), volume, depth and allocation charts.
* One shared WebSocket manager with reference-counted subscriptions, exponential-backoff reconnect and automatic re-subscribe.
* Money: the UI never does floating-point arithmetic on prices. `parseCents("0.29")` parses the string into 29 cents; formatting uses integer division. Unit tested.
* Order form validation mirrors the server rules (the server still re-checks everything). Each submit sends a fresh `Idempotency-Key`.
* Private `user` channel events bump a version counter that triggers refetches of balances and orders, so pages update without polling.

## 9. Performance story (know these numbers)

* Engine: ~10-12M ops/s single-threaded, p99 ≈ 0.3-0.4 µs (mixed flow), 21M ops/s on 4 symbols × 4 threads.
* Full HTTP path: ~115 orders/s, p50 74 ms at 10 users. The engine is about 0.001% of that time; the rest is two Postgres transactions and Python on one event loop.
* To scale: group commit, fewer round trips (stored procedure), shard symbols across processes, put an event log between API and engine.

## 10. Questions about the whole system

* *How would you scale to many machines?* Partition by symbol: each engine process owns a set of books; a gateway routes orders by symbol; an append-only log (Kafka) sequences orders per symbol and doubles as the recovery source; settlement consumers write to the database.
* *What would you change for real money?* Authentication hardening (httpOnly cookies, MFA), audit logging, a double-entry ledger as the only source of balances, regulatory controls (price bands, kill switch), and much more extensive testing.
* *What was the hardest bug or insight?* The multi-core benchmark: adding threads made it slower. Profiling the design (not just the code) showed two hidden shared writes, a `shared_mutex` reader count and an atomic trade counter. Removing them gave a 3.8× speed-up on 4 threads.
* *What are the known limitations?* One API process, throughput bound by the database, only GTC/IOC limit and market orders, candles computed on request. All listed in the README.
