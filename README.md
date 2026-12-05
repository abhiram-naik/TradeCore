# TradeCore

**A simulated stock exchange built around a C++20 price-time priority matching engine.**
Orders flow from a React trading terminal through a FastAPI backend into an in-memory C++ order book (exposed to Python with pybind11), are settled atomically in PostgreSQL, and stream back to every browser over WebSockets.

> **Simulation only.** All six companies are fictional, prices are formed by simulated traders, and balances are play money. TradeCore never connects to a real broker or market.

**Live demo:** _add your Render URL here after deploying_ · click **Try a one-click demo account** on the login page.

![Trading terminal](docs/screenshots/03_trade_terminal.png)

---

## Highlights

* **Real matching engine in C++20**: limit, market and IOC orders, partial fills, cancellation, strict price-time priority, self-trade prevention. `std::map` price levels + intrusive FIFO lists + an object pool; O(1) best price and cancel.
* **Verified correctness**: 45 GoogleTests including a *differential test* that replays 100,000 random operations against a deliberately naive reference model and requires identical trades; also built and run under AddressSanitizer and ThreadSanitizer.
* **Measured performance**: ~10M orders/s single-threaded, p99 < 0.5 µs on mixed flow; benchmark harness found and fixed two multi-core bottlenecks ([BENCHMARKS.md](docs/BENCHMARKS.md)).
* **Money is exact**: every price and balance is an integer number of cents, from the database `BIGINT` columns through C++ `int64_t` to the UI's string-based parser.
* **Consistent under failure**: two-phase reserve → match → settle flow, row locks in a fixed global order (no deadlocks), idempotency keys, `engine_trade_id UNIQUE` against double settlement, automatic book rebuild from the database after a failed settlement or a restart. Failure injection tests prove it.
* **Live market**: bots trade through the same order path as users, so every candle on the chart is a real execution. WebSocket channels for ticker, order book, trade tape and private fills.
* **Professional terminal UI**: dark trading terminal with candlestick + volume charts, depth chart, clickable order book, order entry with validation, portfolio P&L and a full cash ledger.

## Screenshots

| | |
|---|---|
| ![Dashboard](docs/screenshots/02_dashboard.png) Dashboard | ![Markets](docs/screenshots/04_markets.png) Market overview |
| ![Portfolio](docs/screenshots/06_portfolio.png) Portfolio and P&L | ![Account](docs/screenshots/08_account.png) Ledger and live consistency audit |
| ![Orders](docs/screenshots/05_orders.png) Orders | ![Login](docs/screenshots/01_login.png) Login / demo account |

## Architecture

```mermaid
flowchart LR
  UI["React + TS terminal"] -- "REST (JWT)" --> API["FastAPI"]
  UI <-- "WebSocket: book, trades, ticker, fills" --> WS["WS hub"]
  API --> OS["OrderService<br/>reserve → match → settle"]
  SIM["Market simulator bots"] --> OS
  OS --> ENG["C++20 engine<br/>(pybind11 module)"]
  OS -- "ACID transactions" --> DB[("PostgreSQL")]
  OS --> WS
```

* **Engine** (`engine/`): `OrderBook` per symbol (single-threaded, deterministic) wrapped by a thread-safe `Exchange` (one mutex per book, lock-free symbol lookup). Python never matches orders.
* **Backend** (`backend/`): one `asyncio.Lock` per symbol makes the database see fills in exactly the engine's order. PostgreSQL is the source of truth; the engine is a fast in-memory cache of open orders that can always be rebuilt.
* **Frontend** (`frontend/`): served by FastAPI in production, proxied by Vite in development.

Diagrams (component interaction, ER diagram, order sequence, matching workflow) and the trade-off table are in **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**.

### Order book data structures

| Operation | Structure | Complexity |
|---|---|---|
| Best bid / best ask | `std::map<Price, PriceLevel>` (bids `greater<>`, asks `less<>`) → `begin()` | O(1) |
| Add resting order | map lookup/insert + append to the level's FIFO tail | O(log P) |
| Cancel | `unordered_map<OrderId, OrderNode*>` → unlink from doubly linked list | O(1) average (+ O(log P) if the level empties) |
| Match | walk levels from the best price, FIFO inside each level | O(F + L·log P) for F fills, L levels emptied |
| Depth snapshot (k levels) | iterate the map | O(k) |

P = distinct price levels, N = resting orders, memory O(N + P). Order nodes come from a free-list object pool, so the hot path does not call `malloc` per order.

### How an order is processed

1. **Validate** (Pydantic + business rules) and check the idempotency key.
2. Take the **symbol lock**.
3. **Transaction A**: lock the account row, move cash (buys: limit or protection price × qty) or shares (sells) from available to locked, insert the order as `PENDING`.
4. **Engine**: C++ price-time matching returns fills.
5. **Transaction B**: lock accounts → positions → orders in sorted order, insert trades, pay sellers, deliver shares, refund buyers' price improvement, update average cost and realised P&L, update order statuses, write ledger entries.
6. If B fails after retries: reject the order, release its reservation, **rebuild the symbol's book from the database**, return `503`.
7. Publish trades, book and private fill events over WebSockets.

## Tech stack

| Layer | Technologies |
|---|---|
| Matching engine | C++20, STL, CMake, GoogleTest, pybind11, scikit-build-core |
| Backend | Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2 (async, Core), psycopg 3, Alembic, PyJWT, bcrypt |
| Database | PostgreSQL 16: foreign keys, CHECK constraints, partial and unique indexes, row locking |
| Frontend | React 19, TypeScript, Vite, Tailwind CSS v4, Recharts, React Router |
| Infrastructure | Docker (multi-stage), Docker Compose, GitHub Actions (GCC, Clang, ASan, TSan, Postgres service), Render Blueprint |

## Getting started

### Option 1: Docker Compose (everything)

```bash
docker compose up --build
# open http://localhost:8000 and click "Try a one-click demo account"
```

### Option 2: run the pieces locally

Prerequisites: GCC 11+ or Clang 14+, CMake 3.20+, Python 3.11+, Node 20+, PostgreSQL 16 (or `docker compose up -d db`).

```bash
# Engine: build, test, benchmark
cmake -S engine -B engine/build -DCMAKE_BUILD_TYPE=Release
cmake --build engine/build
ctest --test-dir engine/build --output-on-failure
./engine/build/tradecore_bench --quick

# Backend: installs the C++ engine as a Python module, then runs the API
python -m venv .venv && source .venv/bin/activate
pip install ./engine -r backend/requirements-dev.txt
cp .env.example backend/.env
cd backend && alembic upgrade head && uvicorn app.main:app --reload --port 8000

# Frontend (new terminal)
cd frontend && npm ci && npm run dev     # http://localhost:5173
```

Configuration is by environment variables; every one is documented in [`.env.example`](.env.example).

## API

REST under `/api`, OpenAPI docs at `/docs`, WebSocket at `/ws`. All prices and money are **integer cents**.

| | Endpoints |
|---|---|
| Auth | `POST /auth/register`, `POST /auth/login`, `POST /auth/demo`, `GET /auth/me` |
| Market data | `GET /instruments`, `/instruments/{sym}`, `/instruments/{sym}/book`, `/trades`, `/candles` |
| Orders | `POST /orders` (Idempotency-Key), `GET /orders`, `GET /orders/{id}`, `DELETE /orders/{id}` |
| Portfolio | `GET /portfolio`, `GET /trades/me`, `GET /account`, `GET /account/ledger` |
| System | `GET /system/audit`, `GET /system/status`, `GET /healthz` |
| WebSocket | channels `ticker`, `book:SYM`, `trades:SYM`, `user` |

Full reference with request and response examples, error codes and rate limits: **[docs/API.md](docs/API.md)**.

## Testing

| Suite | What it covers | Command |
|---|---|---|
| C++ unit (37) | order book (29): validation, price and time priority, partial fills, multi-level sweeps, market/IOC, protection price, cancel, self-trade prevention, restore; exchange (6); object pool (2) | `ctest --test-dir engine/build` |
| C++ differential (5 seeds × 20,000 ops) | optimised book vs naive reference model: identical trades, statuses and final book | same |
| C++ concurrency (3) | 8 threads × 5,000 orders on 4 symbols, quantity conservation, readers during writes, adding symbols while trading; run under **ThreadSanitizer** in CI | `-DTRADECORE_SANITIZE=thread` |
| Python bindings (4) | pybind11 API, enums, restore, 4 Python threads matching in parallel with the GIL released | `pytest engine/tests/python` |
| API + database (48) | auth, every order type, matching across users, partial fill + cancel, insufficient funds/shares, invalid input, idempotency, self-trade prevention, average cost and P&L, ledger reconciliation, rate limits, candles, WebSockets | `cd backend && pytest` |
| Concurrency (API) | 8 users × 25 random orders concurrently, 20 concurrent buys that can only afford 10, 10 concurrent duplicate requests, cancel-vs-fill races | included above |
| Failure injection | settlement failure → rollback + book rebuild, transient DB error → retry settles exactly once, failed cancel → resync, restart recovery with a stuck `PENDING` order | included above |
| Frontend (9) | cents formatting and parsing without floats, order-form validation | `cd frontend && npm test` |

Every backend test ends by calling the **consistency audit** (`GET /api/system/audit`), which checks: total cash conserved, total shares conserved, locked cash = reserved cash of open buys, locked shares = open sells, order fills = trades, no negative balances, and each in-memory book equals the database's open orders.

Backend tests need PostgreSQL; they create and migrate `tradecore_test` automatically (override with `TEST_DATABASE_URL`).

## Benchmarks

Measured on a 4-vCPU cloud VM (Xeon @ 2.3 GHz), median of 5 runs after a warm-up. Full methodology, all scenarios and the reproduction commands: **[docs/BENCHMARKS.md](docs/BENCHMARKS.md)**.

| Matching engine (C++) | ops/sec | p50 | p99 |
|---|---:|---:|---:|
| Mixed flow, 100k operations | 12.5M | 91 ns | 280 ns |
| Mixed flow, 1M operations | 10.1M | 108 ns | 400 ns |
| Add 1M resting orders, cancel all | 4.9M | 214 ns | 863 ns |
| 4 threads, 4 symbols | 21.1M | – | – |
| 4 threads, 1 symbol (contended) | 1.26M | – | – |

| Full HTTP order path (API + PostgreSQL + engine) | orders/s | p50 | p99 |
|---|---:|---:|---:|
| 10 concurrent users | 118 | 74 ms | 156 ms |
| 50 concurrent users | 116 | 270 ms | 1,458 ms |

The engine handles an order in about 0.1 µs; the full path takes milliseconds because of two database transactions per order in one Python process. The engine is not the bottleneck, and [BENCHMARKS.md](docs/BENCHMARKS.md) lists how to raise end-to-end throughput.

## Deployment

The `Dockerfile` builds the React app, compiles the engine into a Python wheel and produces one ~300 MB image that runs migrations and starts one uvicorn worker. `render.yaml` deploys it to Render's free tier with any PostgreSQL URL (for example Neon's free tier). One worker is deliberate: the order books live in that process's memory.

## Project structure

```
TradeCore/
├── engine/                 C++20 matching engine
│   ├── include/tradecore/  types, object pool, order book, exchange
│   ├── src/                implementations
│   ├── bindings/           pybind11 module
│   ├── tests/              GoogleTest (+ python/ binding tests)
│   └── bench/              benchmark harness
├── backend/
│   ├── app/api/            REST routes, WebSocket endpoint, schemas
│   ├── app/services/       orders (reserve/match/settle/recovery), accounts, market data, simulator, audit, hub
│   ├── app/core/           config, security, errors, logging, rate limiting
│   ├── migrations/         Alembic
│   ├── tests/              pytest (real Postgres + real engine)
│   └── loadtest/           HTTP load test
├── frontend/src/           pages, components, hooks, lib (money, order form)
├── docs/                   architecture, API, benchmarks, screenshots
├── reports/                raw benchmark and load test output
└── Dockerfile, docker-compose.yml, render.yaml, .github/workflows/ci.yml
```

## Limitations and future improvements

* **Single process.** The order books live in one API process, so the API cannot scale horizontally. Next step: shard symbols across engine processes behind a router, with a write-ahead log or event stream (Kafka/Redpanda) as the hand-off between API and engine.
* **Throughput is bounded by PostgreSQL round trips.** Group commit (settle several orders per transaction) and stored procedures would cut per-order latency.
* **Order types.** No stop orders, iceberg orders, auctions, or time-in-force other than GTC/IOC.
* **Market data.** Candles are computed from trades on request; a materialised candle table would be cheaper at scale.
* **Auth.** JWT in `localStorage` keeps the demo simple; an httpOnly cookie with CSRF protection is safer for a real product.
* **Rate limiting** is in memory, which is fine for one process; multiple instances would need Redis.

## Documentation

* [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): diagrams and design decisions
* [docs/API.md](docs/API.md): REST and WebSocket reference
* [docs/BENCHMARKS.md](docs/BENCHMARKS.md): methodology, results, bottlenecks
* [INTERVIEW_NOTES.md](INTERVIEW_NOTES.md): how each component works and likely interview questions
* [CONTRIBUTING.md](CONTRIBUTING.md)

## License

MIT, see [LICENSE](LICENSE).
