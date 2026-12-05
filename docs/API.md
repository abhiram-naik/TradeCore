# TradeCore API

Base URL: `/api`. Interactive OpenAPI docs are served at `/docs` by FastAPI.

**Units:** every price and money field is an **integer number of cents** (`18240` = 182.40). Quantities are whole shares. Nothing is real money.

**Auth:** `Authorization: Bearer <access_token>` from register, login or demo.

**Errors** always use one envelope:

```json
{ "error": { "code": "INSUFFICIENT_FUNDS", "message": "Insufficient funds: ...", "request_id": "6f1c2a9b0d3e4f51" } }
```

| HTTP | Typical codes |
|---|---|
| 401 | `UNAUTHORIZED`, `INVALID_CREDENTIALS` |
| 404 | `UNKNOWN_SYMBOL`, `ORDER_NOT_FOUND`, `NOT_FOUND` |
| 409 | `USERNAME_TAKEN`, `ORDER_NOT_OPEN` |
| 422 | `VALIDATION_ERROR`, `INVALID_PRICE`, `INVALID_QUANTITY`, `INSUFFICIENT_FUNDS`, `INSUFFICIENT_SHARES`, `NO_LIQUIDITY` |
| 429 | `RATE_LIMITED` (with `Retry-After`) |
| 503 | `SETTLEMENT_FAILED`, `CANCEL_FAILED`, `SYMBOL_HALTED` |

## Authentication

| Method | Path | Body | Notes |
|---|---|---|---|
| POST | `/auth/register` | `{username, password}` | 201, returns `{user, access_token}`; starts with 100,000.00 simulated cash |
| POST | `/auth/login` | `{username, password}` | username is case-insensitive |
| POST | `/auth/demo` | – | one-click demo account |
| GET | `/auth/me` | – | current user |

Rate limit: 20 auth requests per minute per IP (configurable).

## Market data (public)

| Method | Path | Notes |
|---|---|---|
| GET | `/instruments` | all tickers: last, 24h open/high/low/volume/turnover, best bid/ask, spread, `simulated: true` |
| GET | `/instruments/{symbol}` | one ticker |
| GET | `/instruments/{symbol}/book?depth=10` | aggregated depth per price level `{price, qty, orders}`, spread, mid |
| GET | `/instruments/{symbol}/trades?limit=50` | recent public trades with aggressor side |
| GET | `/instruments/{symbol}/candles?interval=1m&limit=120` | OHLCV, intervals `1m 5m 15m 1h` |

## Orders

`POST /orders`

```json
{ "symbol": "NOVR", "side": "BUY", "order_type": "LIMIT", "qty": 10, "price_cents": 18240, "tif": "GTC",
  "client_order_id": "optional-idempotency-key" }
```

* `order_type`: `LIMIT` (needs `price_cents`) or `MARKET` (must not have a price; always IOC, protected at ±5% of the touch).
* `tif`: `GTC` (rest the remainder) or `IOC` (cancel the remainder).
* Idempotency: send `client_order_id` or an `Idempotency-Key` header. A retry with the same key returns the original order with **200** and `Idempotent-Replay: true`; the first request returns **201**.
* Rate limit: 10 orders/s per user, burst 20.

Response (also used by `GET /orders/{id}` and `DELETE /orders/{id}`):

```json
{ "id": 42, "symbol": "NOVR", "side": "BUY", "order_type": "LIMIT", "tif": "GTC", "limit_price": 18240,
  "qty": 10, "filled_qty": 4, "remaining_qty": 6, "filled_notional": 72960, "status": "PARTIALLY_FILLED",
  "reject_reason": null, "client_order_id": null, "created_at": "...", "updated_at": "..." }
```

Statuses: `PENDING` (internal, between reserve and settle) → `OPEN` | `PARTIALLY_FILLED` | `FILLED` | `CANCELLED` | `REJECTED`.

| Method | Path | Notes |
|---|---|---|
| GET | `/orders?status=open\|closed\|all&symbol=&limit=&before_id=` | newest first, keyset pagination by `before_id` |
| GET | `/orders/{id}` | own orders only |
| DELETE | `/orders/{id}` | cancel; 409 `ORDER_NOT_OPEN` if already filled/cancelled |

## Portfolio and account

| Method | Path | Notes |
|---|---|---|
| GET | `/portfolio` | cash available/locked, holdings with cost basis, last price, market value, realised and unrealised P&L, total value |
| GET | `/trades/me?symbol=&limit=` | own fills, with maker/taker role |
| GET | `/account` | user + balances |
| GET | `/account/ledger?limit=&before_id=` | every cash movement: `DEPOSIT, BUY_RESERVE, BUY_RELEASE, TRADE_BUY, TRADE_SELL` with `cash_after` |

## System

| Method | Path | Notes |
|---|---|---|
| GET | `/system/audit` | runs 7 consistency invariants (cash and share conservation, locked balances = open orders, fills = trades, no negative balances, engine book = database) |
| GET | `/system/status` | engine info, resting orders per symbol, halted symbols, WebSocket connections |
| GET | `/healthz` | liveness probe |

## WebSocket `/ws?token=<optional JWT>`

Client → server:

```json
{ "op": "subscribe", "channels": ["ticker", "book:NOVR", "trades:NOVR", "user"] }
{ "op": "unsubscribe", "channels": ["book:NOVR"] }
```

Server → client:

| Channel | Payload | Cadence |
|---|---|---|
| `system` | `{connected, authenticated, simulated}` | once on connect |
| `ticker` | array of tickers | every 1 s |
| `book:SYM` | book snapshot (15 levels) | on change, coalesced to ≤ 4/s; immediate snapshot on subscribe |
| `trades:SYM` | one public trade | right after settlement commits |
| `user` | `{type: "order", data: order}` or `{type: "fill", data: fill}` | after commit; requires token |

A bad token closes the socket with code `4401`. Each connection has a bounded queue (256); for a slow client the oldest messages are dropped instead of blocking the exchange.
