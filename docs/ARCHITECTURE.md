# TradeCore architecture

TradeCore is one deployable service plus PostgreSQL:

* **C++20 matching engine** (`engine/`): order books, price-time priority matching, compiled into a Python extension with pybind11.
* **FastAPI backend** (`backend/`): auth, validation, rate limits, the reserve → match → settle transaction flow, recovery, the market simulator, REST and WebSocket APIs.
* **PostgreSQL**: the source of truth for users, balances, positions, orders, trades and the cash ledger.
* **React terminal** (`frontend/`): built by Vite and served by FastAPI as static files.

## 1. High-level architecture

```mermaid
flowchart LR
  subgraph Browser
    UI["React + TypeScript terminal<br/>(Vite, Tailwind, Recharts)"]
  end
  subgraph Service["TradeCore service (one process)"]
    API["FastAPI REST<br/>/api/*"]
    WS["WebSocket hub<br/>/ws"]
    OS["OrderService<br/>reserve → match → settle"]
    SIM["Market simulator<br/>(3 bot accounts)"]
    GW["EngineGateway<br/>per-symbol asyncio.Lock"]
    ENG["tradecore_engine<br/>C++20 via pybind11"]
  end
  DB[("PostgreSQL<br/>source of truth")]

  UI -- "HTTPS JSON (JWT)" --> API
  UI <-- "live book / trades / ticker / fills" --> WS
  API --> OS
  SIM --> OS
  OS --> GW --> ENG
  OS -- "transactions" --> DB
  OS -- "after commit" --> WS
```

## 2. Component interaction

```mermaid
flowchart TB
  routes["api/routes.py<br/>validation (Pydantic), auth, rate limit"] --> orders["services/orders.py<br/>OrderService"]
  routes --> accounts["services/accounts.py<br/>register, portfolio, ledger"]
  routes --> market["services/market.py<br/>tickers, candles, book"]
  routes --> audit["services/audit.py<br/>consistency invariants"]
  orders --> gateway["services/engine_gateway.py"]
  market --> gateway
  audit --> gateway
  gateway --> pyb["bindings/module.cpp (pybind11)"]
  pyb --> exch["Exchange<br/>copy-on-write symbol table,<br/>one mutex per book"]
  exch --> book["OrderBook<br/>std::map levels + intrusive FIFO lists"]
  orders -- "on_settled callback" --> hub["services/hub.py<br/>bounded per-connection queues"]
  sim["services/simulator.py"] --> orders
```

## 3. Database ER diagram

```mermaid
erDiagram
  USERS ||--|| ACCOUNTS : has
  USERS ||--o{ POSITIONS : holds
  INSTRUMENTS ||--o{ POSITIONS : "of"
  USERS ||--o{ ORDERS : places
  INSTRUMENTS ||--o{ ORDERS : "for"
  ORDERS ||--o{ TRADES : "buy side"
  ORDERS ||--o{ TRADES : "sell side"
  USERS ||--o{ LEDGER_ENTRIES : "cash/share movements"
  ORDERS |o--o{ LEDGER_ENTRIES : references
  TRADES |o--o{ LEDGER_ENTRIES : references

  USERS {
    bigint id PK
    varchar username "unique lower()"
    text password_hash
    bool is_bot
  }
  ACCOUNTS {
    bigint user_id PK,FK
    bigint cash_available "CHECK >= 0"
    bigint cash_locked "CHECK >= 0"
  }
  INSTRUMENTS {
    varchar symbol PK
    text name
    bigint reference_price
  }
  POSITIONS {
    bigint user_id PK,FK
    varchar symbol PK,FK
    bigint qty_available "CHECK >= 0"
    bigint qty_locked "CHECK >= 0"
    bigint cost_basis
    bigint realized_pnl
  }
  ORDERS {
    bigint id PK
    bigint user_id FK
    varchar symbol FK
    varchar client_order_id "unique per user"
    varchar side
    varchar order_type
    varchar tif
    bigint limit_price
    bigint reserve_price
    bigint qty
    bigint filled_qty
    bigint filled_notional
    bigint reserved_cash
    varchar status
  }
  TRADES {
    bigint id PK
    bigint engine_trade_id "UNIQUE"
    varchar symbol FK
    bigint buy_order_id FK
    bigint sell_order_id FK
    bigint buyer_id FK
    bigint seller_id FK
    bigint price
    bigint qty
    varchar aggressor_side
  }
  LEDGER_ENTRIES {
    bigint id PK
    bigint user_id FK
    varchar kind
    bigint cash_delta
    bigint locked_delta
    bigint qty_delta
    bigint cash_after
  }
```

Key indexes: `ix_orders_live (symbol, id) WHERE status IN (live)` for book rebuilds; `ux_orders_user_client_id` (partial unique) for idempotency; `ix_trades_symbol_time` for charts and tickers; `ix_ledger_user (user_id, id DESC)` for statements. Every money column is `BIGINT` cents and every balance has a `CHECK (>= 0)` so the database itself refuses a negative balance even if application code had a bug.

## 4. Order execution sequence

```mermaid
sequenceDiagram
  autonumber
  participant C as Client
  participant API as FastAPI
  participant L as Symbol lock
  participant DB as PostgreSQL
  participant E as C++ engine
  participant H as WS hub

  C->>API: POST /api/orders (JWT, Idempotency-Key)
  API->>API: validate, rate limit, idempotent replay check
  API->>L: acquire lock for symbol
  rect rgb(30,40,55)
  note over API,DB: Transaction A: reserve
  API->>DB: SELECT account FOR UPDATE
  API->>DB: move cash (buy) or shares (sell) to locked
  API->>DB: INSERT order status=PENDING
  end
  API->>E: submit(order) — price-time matching
  E-->>API: ExecutionReport (fills, status, self-trade cancels)
  rect rgb(30,40,55)
  note over API,DB: Transaction B: settle (retried on connection errors)
  API->>DB: lock accounts → positions → orders (sorted)
  API->>DB: INSERT trades (engine_trade_id UNIQUE)
  API->>DB: update balances, positions, order statuses, ledger
  end
  alt settlement fails after retries
    API->>DB: reject PENDING order, release reservation
    API->>E: rebuild this symbol's book from DB open orders
    API-->>C: 503 SETTLEMENT_FAILED
  end
  API->>L: release lock
  API->>H: publish trades, book (coalesced), user order/fill events
  API-->>C: 201 order
```

## 5. Matching engine workflow

```mermaid
flowchart TD
  A["submit order"] --> V{"valid qty / price?<br/>duplicate id?"}
  V -- no --> R[REJECTED]
  V -- yes --> S{side}
  S -- BUY --> BA["look at best ask level<br/>asks_.begin()"]
  S -- SELL --> BB["look at best bid level<br/>bids_.begin()"]
  BA --> X{"crosses limit /<br/>protection price?"}
  BB --> X
  X -- no --> REM
  X -- yes --> F["take head of FIFO at that level"]
  F --> SELF{"same user?"}
  SELF -- yes --> STP["cancel resting order<br/>self-trade prevention"] --> F2
  SELF -- no --> T["trade q = min(remaining, resting)<br/>at RESTING price"] --> F2{"level empty?"}
  F2 -- yes --> E["erase level, move to next"] --> X
  F2 -- no --> D{"incoming remaining > 0?"}
  D -- yes --> F
  D -- no --> DONE[FILLED]
  REM{"remaining > 0"}
  REM -- "LIMIT + GTC" --> REST["rest at limit price<br/>append to FIFO tail"]
  REM -- "MARKET or IOC" --> CAN["CANCELLED remainder"]
```

## Key decisions and trade-offs

| Decision | Why | Trade-off |
|---|---|---|
| Integer cents and whole shares everywhere | Exact arithmetic; no `0.1 + 0.2` errors in balances | Tick size fixed at 0.01; fractional shares unsupported |
| Matching in C++, orchestration in Python | Hot path in a compiled language, business flow in a productive one | Two languages, a binding layer to test |
| Single-threaded book per symbol + mutex per book | Deterministic, no lock-free complexity, symbols scale across cores | One very hot symbol cannot use more than one core (benchmark: contended case) |
| Database is the source of truth; engine is a cache of open orders | Crash recovery is "reload open orders in id order" | Two transactions per order; DB round-trips dominate end-to-end latency |
| Per-symbol `asyncio.Lock` around reserve → match → settle | DB sees fills in exactly the engine's order | Throughput per symbol bounded by DB latency |
| One API process | Order books live in memory | No horizontal scaling of the API; see "Future improvements" in the README |
| Bots trade through the real order path | Every chart price is a real execution | Bot activity uses database space, so bot-only history is pruned after `RETENTION_HOURS` |
| Self-trade prevention: cancel resting | Prevents wash trades; simple to reason about | Other policies (cancel newest, decrement) not offered |
| Market orders carry a 5% protection price | Bounds slippage and makes the cash reservation finite | A thin book can leave a market order partly unfilled |
