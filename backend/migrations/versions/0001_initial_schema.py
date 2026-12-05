"""Initial TradeCore schema.

Revision ID: 0001
Revises:
Create Date: 2026-12-05
"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

INSTRUMENTS = [
    # symbol, name, sector, reference price (cents). All companies are fictional.
    ("NOVR", "Novara Robotics", "Industrial Automation", 18240),
    ("QBTX", "Qubitex Systems", "Quantum Computing", 6420),
    ("HLXB", "Helixa Biotherapeutics", "Biotech", 4175),
    ("ORBF", "Orbital Freightways", "Space Logistics", 11890),
    ("VRDE", "Verdane Energy", "Renewables", 2735),
    ("LUMS", "Lumos Semiconductors", "Semiconductors", 25610),
]


def upgrade() -> None:
    op.execute("""
    CREATE TABLE users (
        id            BIGSERIAL PRIMARY KEY,
        username      VARCHAR(32) NOT NULL,
        password_hash TEXT NOT NULL,
        is_bot        BOOLEAN NOT NULL DEFAULT false,
        created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
    );
    CREATE UNIQUE INDEX ux_users_username_lower ON users (lower(username));

    CREATE TABLE accounts (
        user_id        BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        cash_available BIGINT NOT NULL CHECK (cash_available >= 0),
        cash_locked    BIGINT NOT NULL DEFAULT 0 CHECK (cash_locked >= 0),
        updated_at     TIMESTAMPTZ NOT NULL DEFAULT now()
    );

    CREATE TABLE instruments (
        symbol          VARCHAR(8) PRIMARY KEY,
        name            TEXT NOT NULL,
        sector          TEXT NOT NULL,
        reference_price BIGINT NOT NULL CHECK (reference_price > 0),
        is_active       BOOLEAN NOT NULL DEFAULT true
    );

    CREATE TABLE positions (
        user_id       BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        symbol        VARCHAR(8) NOT NULL REFERENCES instruments(symbol),
        qty_available BIGINT NOT NULL DEFAULT 0 CHECK (qty_available >= 0),
        qty_locked    BIGINT NOT NULL DEFAULT 0 CHECK (qty_locked >= 0),
        cost_basis    BIGINT NOT NULL DEFAULT 0 CHECK (cost_basis >= 0),
        realized_pnl  BIGINT NOT NULL DEFAULT 0,
        PRIMARY KEY (user_id, symbol)
    );

    CREATE TABLE orders (
        id              BIGSERIAL PRIMARY KEY,
        user_id         BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        symbol          VARCHAR(8) NOT NULL REFERENCES instruments(symbol),
        client_order_id VARCHAR(64),
        side            VARCHAR(4) NOT NULL CHECK (side IN ('BUY', 'SELL')),
        order_type      VARCHAR(6) NOT NULL CHECK (order_type IN ('LIMIT', 'MARKET')),
        tif             VARCHAR(3) NOT NULL CHECK (tif IN ('GTC', 'IOC')),
        limit_price     BIGINT CHECK (limit_price > 0),
        reserve_price   BIGINT NOT NULL CHECK (reserve_price > 0),
        qty             BIGINT NOT NULL CHECK (qty > 0),
        filled_qty      BIGINT NOT NULL DEFAULT 0 CHECK (filled_qty >= 0 AND filled_qty <= qty),
        filled_notional BIGINT NOT NULL DEFAULT 0 CHECK (filled_notional >= 0),
        reserved_cash   BIGINT NOT NULL DEFAULT 0 CHECK (reserved_cash >= 0),
        status          VARCHAR(16) NOT NULL CHECK (status IN
                          ('PENDING', 'OPEN', 'PARTIALLY_FILLED', 'FILLED', 'CANCELLED', 'REJECTED')),
        reject_reason   VARCHAR(32),
        created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
        CHECK ((order_type = 'LIMIT') = (limit_price IS NOT NULL))
    );
    -- Idempotency: a client order id can be used once per user.
    CREATE UNIQUE INDEX ux_orders_user_client_id ON orders (user_id, client_order_id)
        WHERE client_order_id IS NOT NULL;
    -- Recovery + order book rebuild scans only live orders, in id (= time) order.
    CREATE INDEX ix_orders_live ON orders (symbol, id)
        WHERE status IN ('PENDING', 'OPEN', 'PARTIALLY_FILLED');
    CREATE INDEX ix_orders_user_created ON orders (user_id, id DESC);

    CREATE TABLE trades (
        id              BIGSERIAL PRIMARY KEY,
        engine_trade_id BIGINT NOT NULL UNIQUE,  -- prevents settling one execution twice
        symbol          VARCHAR(8) NOT NULL REFERENCES instruments(symbol),
        buy_order_id    BIGINT NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
        sell_order_id   BIGINT NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
        buyer_id        BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        seller_id       BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        price           BIGINT NOT NULL CHECK (price > 0),
        qty             BIGINT NOT NULL CHECK (qty > 0),
        aggressor_side  VARCHAR(4) NOT NULL CHECK (aggressor_side IN ('BUY', 'SELL')),
        involves_human  BOOLEAN NOT NULL DEFAULT false,
        executed_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
        CHECK (buyer_id <> seller_id)
    );
    CREATE INDEX ix_trades_symbol_time ON trades (symbol, executed_at DESC);
    CREATE INDEX ix_trades_buyer ON trades (buyer_id, id DESC);
    CREATE INDEX ix_trades_seller ON trades (seller_id, id DESC);
    CREATE INDEX ix_trades_buy_order ON trades (buy_order_id);
    CREATE INDEX ix_trades_sell_order ON trades (sell_order_id);

    CREATE TABLE ledger_entries (
        id           BIGSERIAL PRIMARY KEY,
        user_id      BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        kind         VARCHAR(16) NOT NULL CHECK (kind IN
                       ('DEPOSIT', 'SHARE_GRANT', 'BUY_RESERVE', 'BUY_RELEASE', 'TRADE_BUY', 'TRADE_SELL')),
        symbol       VARCHAR(8),
        cash_delta   BIGINT NOT NULL DEFAULT 0,
        locked_delta BIGINT NOT NULL DEFAULT 0,
        qty_delta    BIGINT NOT NULL DEFAULT 0,
        cash_after   BIGINT NOT NULL,
        order_id     BIGINT REFERENCES orders(id) ON DELETE SET NULL,
        trade_id     BIGINT REFERENCES trades(id) ON DELETE SET NULL,
        note         TEXT,
        created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
    );
    CREATE INDEX ix_ledger_user ON ledger_entries (user_id, id DESC);
    """)
    values = ", ".join(f"('{s}', '{n}', '{sec}', {p})" for s, n, sec, p in INSTRUMENTS)
    op.execute(f"INSERT INTO instruments (symbol, name, sector, reference_price) VALUES {values}")


def downgrade() -> None:
    op.execute("""
    DROP TABLE IF EXISTS ledger_entries;
    DROP TABLE IF EXISTS trades;
    DROP TABLE IF EXISTS orders;
    DROP TABLE IF EXISTS positions;
    DROP TABLE IF EXISTS instruments;
    DROP TABLE IF EXISTS accounts;
    DROP TABLE IF EXISTS users;
    """)
