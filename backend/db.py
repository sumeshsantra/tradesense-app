"""SQLite access: connection settings, versioned migrations, and the transaction helper."""
from __future__ import annotations

import contextlib
import sqlite3

SCHEMA_V1 = """
BEGIN;
CREATE TABLE users (
    id         INTEGER PRIMARY KEY,
    username   TEXT NOT NULL UNIQUE COLLATE NOCASE CHECK (length(username) BETWEEN 3 AND 32),
    pw_hash    TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE sessions (
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at TEXT NOT NULL
);
CREATE INDEX sessions_user ON sessions(user_id);
-- Money is stored as integer micro-dollars (1e-6 USD), quantity as integer micro-units.
CREATE TABLE accounts (
    user_id       INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    starting_cash INTEGER NOT NULL CHECK (starting_cash > 0),
    cash          INTEGER NOT NULL CHECK (cash >= 0),
    realized_pnl  INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE holdings (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    symbol  TEXT    NOT NULL,
    qty     INTEGER NOT NULL CHECK (qty > 0),
    cost    INTEGER NOT NULL CHECK (cost >= 0),   -- total cost basis, avoids rounding drift
    PRIMARY KEY (user_id, symbol)
);
CREATE TABLE trades (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    idem_key       TEXT    NOT NULL,
    req_hash       TEXT    NOT NULL,
    created_at     TEXT    NOT NULL,
    symbol         TEXT    NOT NULL,
    side           TEXT    NOT NULL CHECK (side IN ('BUY', 'SELL')),
    qty            INTEGER NOT NULL CHECK (qty > 0),
    price          INTEGER NOT NULL CHECK (price > 0),   -- USD micros per unit
    total          INTEGER NOT NULL CHECK (total >= 0),
    realized       INTEGER NOT NULL DEFAULT 0,
    quote_currency TEXT    NOT NULL,
    fx_rate        TEXT    NOT NULL,                     -- USD per 1 unit of quote_currency
    UNIQUE (user_id, idem_key)
);
CREATE INDEX trades_user_recent ON trades(user_id, id DESC);
PRAGMA user_version = 1;
COMMIT;
"""

SCHEMA_V2 = """
BEGIN;
ALTER TABLE trades ADD COLUMN strategy TEXT NOT NULL DEFAULT 'MANUAL';
ALTER TABLE trades ADD COLUMN note TEXT NOT NULL DEFAULT '';
CREATE TABLE pending_orders (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    symbol          TEXT    NOT NULL,
    side            TEXT    NOT NULL CHECK (side IN ('BUY', 'SELL')),
    order_type      TEXT    NOT NULL CHECK (order_type IN ('LIMIT', 'STOP_LOSS', 'TAKE_PROFIT')),
    qty             INTEGER NOT NULL CHECK (qty > 0),
    trigger_price   INTEGER NOT NULL CHECK (trigger_price > 0),
    status          TEXT    NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'FILLED', 'CANCELLED', 'REJECTED')),
    strategy        TEXT    NOT NULL DEFAULT 'MANUAL',
    note            TEXT    NOT NULL DEFAULT '',
    created_at      TEXT    NOT NULL,
    updated_at      TEXT    NOT NULL,
    filled_trade_id INTEGER REFERENCES trades(id) ON DELETE SET NULL,
    reject_reason   TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX pending_orders_user_status ON pending_orders(user_id, status, id DESC);
CREATE TABLE equity_snapshots (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at      TEXT    NOT NULL,
    cash            INTEGER NOT NULL,
    positions_value INTEGER NOT NULL,
    equity          INTEGER NOT NULL,
    realized_pnl    INTEGER NOT NULL
);
CREATE INDEX equity_snapshots_user ON equity_snapshots(user_id, id ASC);
CREATE TABLE watchlists (
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    symbol     TEXT    NOT NULL,
    created_at TEXT    NOT NULL,
    PRIMARY KEY (user_id, symbol)
);
PRAGMA user_version = 2;
COMMIT;
"""
MIGRATIONS = [SCHEMA_V1, SCHEMA_V2]


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=5.0, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    return conn


def migrate(conn: sqlite3.Connection) -> int:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    for target, script in enumerate(MIGRATIONS, start=1):
        if target > version:
            conn.executescript(script)
    return conn.execute("PRAGMA user_version").fetchone()[0]


@contextlib.contextmanager
def tx(conn: sqlite3.Connection):
    """Write transaction. BEGIN IMMEDIATE takes the write lock *before* any read."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")
