"""SQLite-backed Paper Trading & Virtual Portfolio Engine."""
from __future__ import annotations

from contextlib import closing
import datetime as dt
import math
import os
import sqlite3
from typing import Dict, Optional, Tuple

import pandas as pd

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(APP_DIR, "paper_trading.db")
DEFAULT_CASH = 100_000.0
_EPS = 1e-9


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10.0, check_same_thread=False)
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
    with closing(_conn()) as c:
        with c:
            row = c.execute("SELECT cash, realized_pnl FROM account WHERE id=1").fetchone()
    return {"cash": float(row[0]), "realized_pnl": float(row[1])}


def reset_account(starting_cash: float = DEFAULT_CASH) -> None:
    cash_val = float(starting_cash)
    if not math.isfinite(cash_val) or cash_val <= 0:
        raise ValueError("starting_cash must be a finite positive number.")
    with closing(_conn()) as c:
        with c:
            c.execute("UPDATE account SET cash=?, realized_pnl=0.0 WHERE id=1", (cash_val,))
            c.execute("DELETE FROM holdings")
            c.execute("DELETE FROM trades")


def get_position(symbol: str) -> Optional[Dict[str, float]]:
    sym = str(symbol or "").strip().upper()
    if not sym:
        return None
    with closing(_conn()) as c:
        with c:
            row = c.execute(
                "SELECT qty, avg_price FROM holdings WHERE symbol=? AND qty > ?",
                (sym, _EPS),
            ).fetchone()
    if not row:
        return None
    return {"qty": float(row[0]), "avg_price": float(row[1])}


def get_holdings() -> pd.DataFrame:
    with closing(_conn()) as c:
        with c:
            return pd.read_sql_query(
                "SELECT symbol, qty, avg_price FROM holdings WHERE qty > ? ORDER BY symbol ASC",
                c,
                params=(_EPS,),
            )


def get_trades(limit: Optional[int] = None) -> pd.DataFrame:
    query = "SELECT timestamp, symbol, side, qty, price, total FROM trades ORDER BY id DESC"
    params: Tuple = ()
    if limit is not None and int(limit) > 0:
        query += " LIMIT ?"
        params = (int(limit),)
    with closing(_conn()) as c:
        with c:
            return pd.read_sql_query(query, c, params=params)


def execute_trade(symbol: str, side: str, qty: float, price: float) -> Tuple[bool, str]:
    sym = str(symbol or "").strip().upper()
    side_up = str(side or "").strip().upper()
    if not sym:
        return False, "Invalid symbol; trade not placed."
    if not (math.isfinite(qty) and math.isfinite(price)) or qty <= 0 or price <= 0:
        return False, "No valid price or quantity; trade not placed."

    now = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    with closing(_conn()) as c:
        with c:
            c.execute("BEGIN IMMEDIATE")  # lock before reading, so trades cannot overlap
            cash, realized = c.execute("SELECT cash, realized_pnl FROM account WHERE id=1").fetchone()
            cash = float(cash)
            realized = float(realized)
            row = c.execute("SELECT qty, avg_price FROM holdings WHERE symbol=?", (sym,)).fetchone()
            cur_qty, cur_avg = (float(row[0]), float(row[1])) if row else (0.0, 0.0)

            if side_up == "BUY":
                exec_qty = float(qty)
                total = exec_qty * float(price)
                if total > cash + _EPS:
                    return False, f"Insufficient virtual cash (${cash:,.2f} available, ${total:,.2f} needed)."
                total = min(total, cash)
                new_qty = cur_qty + exec_qty
                new_avg = ((cur_qty * cur_avg) + total) / new_qty
                c.execute("UPDATE account SET cash=? WHERE id=1", (max(0.0, cash - total),))
                c.execute(
                    "INSERT OR REPLACE INTO holdings (symbol, qty, avg_price) VALUES (?, ?, ?)",
                    (sym, new_qty, new_avg),
                )
            elif side_up == "SELL":
                if cur_qty <= _EPS:
                    return False, f"No holdings in {sym} to sell."
                if qty > cur_qty + _EPS:
                    return False, f"Insufficient holdings ({cur_qty:.4f} {sym} held)."
                exec_qty = min(float(qty), cur_qty)
                total = exec_qty * float(price)
                pnl = (float(price) - cur_avg) * exec_qty
                new_qty = cur_qty - exec_qty
                c.execute(
                    "UPDATE account SET cash=?, realized_pnl=? WHERE id=1",
                    (cash + total, realized + pnl),
                )
                if new_qty <= _EPS:
                    c.execute("DELETE FROM holdings WHERE symbol=?", (sym,))
                else:
                    c.execute("UPDATE holdings SET qty=? WHERE symbol=?", (new_qty, sym))
            else:
                return False, "Invalid side (expected BUY or SELL)."

            c.execute(
                "INSERT INTO trades (timestamp, symbol, side, qty, price, total) VALUES (?, ?, ?, ?, ?, ?)",
                (now, sym, side_up, exec_qty, float(price), total),
            )
    return True, f"{side_up} {exec_qty:.4f} {sym} @ ${float(price):,.2f} executed (${total:,.2f})."
