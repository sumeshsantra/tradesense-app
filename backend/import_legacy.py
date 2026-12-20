"""One-off: copy an old paper_trading.db (single-user, float-based) into a user's account.

    python -m backend.import_legacy --api-db trading.db --legacy paper_trading.db --user alice
The user must already exist (register first). Legacy prices are assumed to be USD.
"""
import argparse
import sqlite3
from decimal import Decimal

from . import db
from .db import tx
from .service import MICRO, now_iso, to_micro


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--api-db", required=True)
    ap.add_argument("--legacy", required=True)
    ap.add_argument("--user", required=True)
    a = ap.parse_args()

    old = sqlite3.connect(f"file:{a.legacy}?mode=ro", uri=True)
    cash, realized = old.execute("SELECT cash, realized_pnl FROM account WHERE id=1").fetchone()
    holdings = old.execute("SELECT symbol, qty, avg_price FROM holdings WHERE qty > 0").fetchall()
    trades = old.execute("SELECT id, timestamp, symbol, side, qty, price, total FROM trades ORDER BY id").fetchall()

    conn = db.connect(a.api_db)
    db.migrate(conn)
    u = conn.execute("SELECT id FROM users WHERE username=?", (a.user,)).fetchone()
    if not u:
        raise SystemExit(f"User '{a.user}' not found. Register first.")
    uid = u["id"]
    if conn.execute("SELECT 1 FROM trades WHERE user_id=?", (uid,)).fetchone():
        raise SystemExit("That user already has trades; refusing to import over them.")

    net = sum((to_micro(Decimal(repr(t[6]))) if t[3] == "SELL" else -to_micro(Decimal(repr(t[6])))) for t in trades)
    cash_u = to_micro(Decimal(repr(cash)))
    start = cash_u - net                      # makes cash == start + ledger hold exactly
    if start <= 0:
        raise SystemExit("Legacy data does not add up (derived starting cash <= 0). Aborting.")

    with tx(conn):
        conn.execute("DELETE FROM holdings WHERE user_id=?", (uid,))
        conn.execute("UPDATE accounts SET starting_cash=?, cash=?, realized_pnl=? WHERE user_id=?",
                     (start, cash_u, to_micro(Decimal(repr(realized))), uid))
        for sym, qty, avg in holdings:
            q = to_micro(Decimal(repr(qty)))
            conn.execute("INSERT INTO holdings (user_id, symbol, qty, cost) VALUES (?, ?, ?, ?)",
                         (uid, sym, q, q * to_micro(Decimal(repr(avg))) // MICRO))
        for tid, ts, sym, side, qty, price, total in trades:
            conn.execute("""INSERT INTO trades (user_id, idem_key, req_hash, created_at, symbol, side, qty, price, total,
                            realized, quote_currency, fx_rate) VALUES (?, ?, 'legacy', ?, ?, ?, ?, ?, ?, 0, 'USD', '1')""",
                         (uid, f"legacy-{tid}", ts.replace(" ", "T") + "Z", sym, side, to_micro(Decimal(repr(qty))),
                          to_micro(Decimal(repr(price))), to_micro(Decimal(repr(total)))))
    print(f"Imported {len(trades)} trades and {len(holdings)} holdings for {a.user}.")


if __name__ == "__main__":
    main()
