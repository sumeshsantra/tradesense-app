"""SQLite-backed Paper Trading & Virtual Portfolio Engine."""
from __future__ import annotations

import datetime as dt
import math
import os
import sqlite3
from typing import Dict, Tuple

import pandas as pd

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(APP_DIR, "paper_trading.db")
DEFAULT_CASH = 100_000.0


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.execute("CREATE TABLE IF NOT EXISTS account (id INTEGER PRIMARY KEY, cash REAL, realized_pnl REAL)")
    conn.execute("CREATE TABLE IF NOT EXISTS holdings (symbol TEXT PRIMARY KEY, qty REAL, avg_price REAL)")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT,
            symbol TEXT,
            side TEXT,
            qty REAL,
            price REAL,
            total REAL
        )
    """)
    cur = conn.execute("SELECT COUNT(*) FROM account").fetchone()[0]
    if cur == 0:
        conn.execute("INSERT INTO account (id, cash, realized_pnl) VALUES (1, ?, 0.0)", (DEFAULT_CASH,))
    conn.commit()
    return conn


def get_account() -> Dict[str, float]:
    with _conn() as c:
        row = c.execute("SELECT cash, realized_pnl FROM account WHERE id=1").fetchone()
    return {"cash": float(row[0]), "realized_pnl": float(row[1])}


def reset_account(starting_cash: float = DEFAULT_CASH) -> None:
    with _conn() as c:
        c.execute("UPDATE account SET cash=?, realized_pnl=0.0 WHERE id=1", (float(starting_cash),))
        c.execute("DELETE FROM holdings")
        c.execute("DELETE FROM trades")
        c.commit()


def get_holdings() -> pd.DataFrame:
    with _conn() as c:
        return pd.read_sql_query("SELECT symbol, qty, avg_price FROM holdings WHERE qty > 0", c)


def get_trades() -> pd.DataFrame:
    with _conn() as c:
        return pd.read_sql_query("SELECT timestamp, symbol, side, qty, price, total FROM trades ORDER BY id DESC", c)


def execute_trade(symbol: str, side: str, qty: float, price: float) -> Tuple[bool, str]:
    sym = str(symbol).strip().upper()
    if not (math.isfinite(qty) and math.isfinite(price)) or qty <= 0 or price <= 0:
        return False, "No valid price or quantity; trade not placed."

    total = qty * price
    now = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    with _conn() as c:
        c.execute("BEGIN IMMEDIATE")  # lock before reading, so trades cannot overlap
        cash, realized = c.execute("SELECT cash, realized_pnl FROM account WHERE id=1").fetchone()
        row = c.execute("SELECT qty, avg_price FROM holdings WHERE symbol=?", (sym,)).fetchone()
        cur_qty, cur_avg = (float(row[0]), float(row[1])) if row else (0.0, 0.0)

        if side == "BUY":
            if total > cash:
                return False, f"Insufficient virtual cash (${cash:,.2f} available, ${total:,.2f} needed)."
            new_qty = cur_qty + qty
            new_avg = ((cur_qty * cur_avg) + total) / new_qty
            c.execute("UPDATE account SET cash=? WHERE id=1", (cash - total,))
            c.execute("INSERT OR REPLACE INTO holdings (symbol, qty, avg_price) VALUES (?, ?, ?)", (sym, new_qty, new_avg))
        elif side == "SELL":
            if qty > cur_qty:
                return False, f"Insufficient holdings ({cur_qty:.4f} {sym} held)."
            pnl = (price - cur_avg) * qty
            new_qty = cur_qty - qty
            c.execute("UPDATE account SET cash=?, realized_pnl=? WHERE id=1", (cash + total, realized + pnl))
            if new_qty <= 1e-9:
                c.execute("DELETE FROM holdings WHERE symbol=?", (sym,))
            else:
                c.execute("UPDATE holdings SET qty=? WHERE symbol=?", (new_qty, sym))
        else:
            return False, "Invalid side."

        c.execute("INSERT INTO trades (timestamp, symbol, side, qty, price, total) VALUES (?, ?, ?, ?, ?, ?)",
                  (now, sym, side, qty, price, total))
        c.commit()
    return True, f"{side} {qty:.4f} {sym} @ {price:,.2f} executed."
