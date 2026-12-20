"""Trading rules. Every state change here is atomic and safe to replay."""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import os
import secrets
import sqlite3
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_EVEN
from typing import Dict, List, Optional

from .db import tx
from .errors import ApiError
from .market import MarketData

MICRO = 1_000_000
START_CASH = 100_000 * MICRO
SESSION_DAYS = 7
DEFAULT_WATCHLIST = ("AAPL", "NVDA", "RELIANCE.NS", "TCS.NS", "BTC-USD", "ETH-USD")


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def to_micro(d: Decimal) -> int:
    return int((d * MICRO).to_integral_value(ROUND_HALF_EVEN))


def fmt(micros: int) -> str:
    sign = "-" if micros < 0 else ""
    return f"{sign}{abs(micros) // MICRO}.{abs(micros) % MICRO:06d}"


# ---------- auth ----------
def hash_password(pw: str) -> str:
    salt = os.urandom(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${h.hex()}"


def verify_password(pw: str, stored: Optional[str]) -> bool:
    # Unknown users still pay the hashing cost, so timing does not reveal who exists.
    stored = stored or "scrypt$" + "00" * 16 + "$" + "00" * 32
    _, salt, h = stored.split("$")
    got = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1, dklen=32)
    return hmac.compare_digest(got.hex(), h)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def register(conn: sqlite3.Connection, username: str, password: str) -> int:
    try:
        with tx(conn):
            ts = now_iso()
            cur = conn.execute("INSERT INTO users (username, pw_hash, created_at) VALUES (?, ?, ?)",
                               (username, hash_password(password), ts))
            uid = cur.lastrowid
            conn.execute("INSERT INTO accounts (user_id, starting_cash, cash) VALUES (?, ?, ?)",
                         (uid, START_CASH, START_CASH))
            conn.execute(
                "INSERT INTO equity_snapshots (user_id, created_at, cash, positions_value, equity, realized_pnl) VALUES (?, ?, ?, 0, ?, 0)",
                (uid, ts, START_CASH, START_CASH),
            )
            for sym in DEFAULT_WATCHLIST:
                conn.execute(
                    "INSERT OR IGNORE INTO watchlists (user_id, symbol, created_at) VALUES (?, ?, ?)",
                    (uid, sym, ts),
                )
    except sqlite3.IntegrityError:
        raise ApiError(409, "username_taken", "That username is already taken.")
    return uid


def login(conn: sqlite3.Connection, username: str, password: str) -> str:
    row = conn.execute("SELECT id, pw_hash FROM users WHERE username=?", (username,)).fetchone()
    ok = verify_password(password, row["pw_hash"] if row else None)
    if not row or not ok:
        raise ApiError(401, "bad_credentials", "Wrong username or password.")
    token = secrets.token_urlsafe(32)
    expires = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=SESSION_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with tx(conn):
        conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now_iso(),))
        conn.execute("INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
                     (_token_hash(token), row["id"], expires))
    return token


def user_for_token(conn: sqlite3.Connection, token: str) -> Optional[int]:
    row = conn.execute("SELECT user_id FROM sessions WHERE token_hash=? AND expires_at > ?",
                       (_token_hash(token), now_iso())).fetchone()
    return int(row["user_id"]) if row else None


def logout(conn: sqlite3.Connection, token: str) -> None:
    with tx(conn):
        conn.execute("DELETE FROM sessions WHERE token_hash=?", (_token_hash(token),))


# ---------- trading ----------
def _trade_dict(r: sqlite3.Row) -> dict:
    keys = r.keys()
    return {"id": r["id"], "time": r["created_at"], "symbol": r["symbol"], "side": r["side"],
            "qty": fmt(r["qty"]), "price_usd": fmt(r["price"]), "total_usd": fmt(r["total"]),
            "realized_pnl_usd": fmt(r["realized"]), "quote_currency": r["quote_currency"],
            "fx_rate": r["fx_rate"],
            "strategy": r["strategy"] if "strategy" in keys else "MANUAL",
            "note": r["note"] if "note" in keys else ""}


def _pending_dict(r: sqlite3.Row) -> dict:
    return {
        "id": r["id"],
        "symbol": r["symbol"],
        "side": r["side"],
        "order_type": r["order_type"],
        "qty": fmt(r["qty"]),
        "trigger_price_usd": fmt(r["trigger_price"]),
        "status": r["status"],
        "strategy": r["strategy"],
        "note": r["note"],
        "created_at": r["created_at"],
        "updated_at": r["updated_at"],
        "filled_trade_id": r["filled_trade_id"],
        "reject_reason": r["reject_reason"],
    }


def _find(conn, user_id: int, key: str, req_hash: str) -> Optional[dict]:
    r = conn.execute("SELECT * FROM trades WHERE user_id=? AND idem_key=?", (user_id, key)).fetchone()
    if r is None:
        return None
    if r["req_hash"] != req_hash:
        raise ApiError(409, "idempotency_key_conflict", "This Idempotency-Key was already used for a different order.")
    return {**_trade_dict(r), "replayed": True}


def _clean_strategy(raw: Optional[str]) -> str:
    s = (raw or "MANUAL").strip().upper()
    return s[:32] if s else "MANUAL"


def _clean_note(raw: Optional[str]) -> str:
    return (raw or "").strip()[:240]


def _insert_snapshot(conn: sqlite3.Connection, user_id: int, ts: str, cash: int, pos_val: int, realized: int) -> None:
    conn.execute(
        "INSERT INTO equity_snapshots (user_id, created_at, cash, positions_value, equity, realized_pnl) VALUES (?, ?, ?, ?, ?, ?)",
        (user_id, ts, cash, pos_val, cash + pos_val, realized),
    )


def place_order(
    conn: sqlite3.Connection,
    market: MarketData,
    user_id: int,
    idem_key: str,
    symbol: str,
    side: str,
    qty: Decimal,
    strategy: str = "MANUAL",
    note: str = "",
    stop_loss_usd: Optional[Decimal] = None,
    take_profit_usd: Optional[Decimal] = None,
) -> dict:
    qty_u = to_micro(qty)
    if qty_u <= 0:
        raise ApiError(422, "bad_quantity", "Quantity must be at least 0.000001.")
    if side != "BUY" and (stop_loss_usd is not None or take_profit_usd is not None):
        raise ApiError(422, "invalid_bracket", "Stop-loss and take-profit brackets are supported on BUY orders.")

    sl_u = to_micro(stop_loss_usd) if stop_loss_usd is not None else None
    tp_u = to_micro(take_profit_usd) if take_profit_usd is not None else None
    if sl_u is not None and sl_u <= 0:
        raise ApiError(422, "invalid_bracket", "Stop-loss price must be positive.")
    if tp_u is not None and tp_u <= 0:
        raise ApiError(422, "invalid_bracket", "Take-profit price must be positive.")

    hash_parts = f"{symbol}|{side}|{qty_u}"
    if sl_u is not None or tp_u is not None:
        hash_parts += f"|{sl_u or 0}|{tp_u or 0}"
    req_hash = hashlib.sha256(hash_parts.encode()).hexdigest()

    if (hit := _find(conn, user_id, idem_key, req_hash)) is not None:
        return hit

    # Network calls happen BEFORE the write lock is taken, never inside it.
    q = market.quote(symbol)
    rate = market.usd_rate(q.currency)
    if not (q.price.is_finite() and rate.is_finite()) or q.price <= 0 or rate <= 0:
        raise ApiError(503, "bad_price", "Price or exchange rate unavailable; order not placed.")
    price = to_micro(q.price * rate)
    if price <= 0:
        raise ApiError(503, "bad_price", "Price or exchange rate unavailable; order not placed.")

    if sl_u is not None and sl_u >= price:
        raise ApiError(422, "invalid_bracket", f"Stop-loss (${fmt(sl_u)}) must be below execution price (${fmt(price)}).")
    if tp_u is not None and tp_u <= price:
        raise ApiError(422, "invalid_bracket", f"Take-profit (${fmt(tp_u)}) must be above execution price (${fmt(price)}).")

    clean_strat = _clean_strategy(strategy)
    clean_note = _clean_note(note)
    ts = now_iso()
    bracket_orders: List[dict] = []

    with tx(conn):
        if (hit := _find(conn, user_id, idem_key, req_hash)) is not None:
            return hit
        acct = conn.execute("SELECT cash, realized_pnl FROM accounts WHERE user_id=?", (user_id,)).fetchone()
        held = conn.execute("SELECT qty, cost FROM holdings WHERE user_id=? AND symbol=?", (user_id, symbol)).fetchone()
        h_qty, h_cost = (held["qty"], held["cost"]) if held else (0, 0)
        realized = 0
        new_cash = acct["cash"]
        new_realized = acct["realized_pnl"]

        if side == "BUY":
            total = -(-qty_u * price // MICRO)                  # round up: buyer never underpays
            if total > acct["cash"]:
                raise ApiError(422, "insufficient_cash",
                               f"Need ${fmt(total)} but only ${fmt(acct['cash'])} available.")
            new_cash = acct["cash"] - total
            conn.execute("UPDATE accounts SET cash=? WHERE user_id=?", (new_cash, user_id))
            conn.execute("""INSERT INTO holdings (user_id, symbol, qty, cost) VALUES (?, ?, ?, ?)
                            ON CONFLICT(user_id, symbol) DO UPDATE SET qty=qty+excluded.qty, cost=cost+excluded.cost""",
                         (user_id, symbol, qty_u, total))
        else:
            if qty_u > h_qty:
                raise ApiError(422, "insufficient_holdings", f"You hold {fmt(h_qty)} {symbol}.")
            total = qty_u * price // MICRO                       # round down: seller never overcollects
            cost_out = h_cost if qty_u == h_qty else h_cost * qty_u // h_qty
            realized = total - cost_out
            new_cash = acct["cash"] + total
            new_realized = acct["realized_pnl"] + realized
            conn.execute("UPDATE accounts SET cash=?, realized_pnl=? WHERE user_id=?",
                         (new_cash, new_realized, user_id))
            if qty_u == h_qty:
                conn.execute("DELETE FROM holdings WHERE user_id=? AND symbol=?", (user_id, symbol))
            else:
                conn.execute("UPDATE holdings SET qty=qty-?, cost=cost-? WHERE user_id=? AND symbol=?",
                             (qty_u, cost_out, user_id, symbol))

        cur = conn.execute(
            """INSERT INTO trades (user_id, idem_key, req_hash, created_at, symbol, side, qty, price, total,
                                   realized, quote_currency, fx_rate, strategy, note)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (user_id, idem_key, req_hash, ts, symbol, side, qty_u, price, total, realized,
             q.currency, format(rate, "f"), clean_strat, clean_note))
        trade_id = cur.lastrowid

        for otype, trig in (("STOP_LOSS", sl_u), ("TAKE_PROFIT", tp_u)):
            if trig is not None:
                p_cur = conn.execute(
                    """INSERT INTO pending_orders (user_id, symbol, side, order_type, qty, trigger_price, status,
                                                   strategy, note, created_at, updated_at)
                       VALUES (?, ?, 'SELL', ?, ?, ?, 'OPEN', ?, ?, ?, ?)""",
                    (user_id, symbol, otype, qty_u, trig, clean_strat,
                     f"Bracket {otype.replace('_', ' ')} for trade #{trade_id}", ts, ts),
                )
                b_row = conn.execute("SELECT * FROM pending_orders WHERE id=?", (p_cur.lastrowid,)).fetchone()
                bracket_orders.append(_pending_dict(b_row))

        # Estimate mark-to-market positions value for snapshot using current symbol price + cost for others
        h_rows = conn.execute("SELECT symbol, qty, cost FROM holdings WHERE user_id=?", (user_id,)).fetchall()
        pos_val = sum((hr["qty"] * price // MICRO if hr["symbol"] == symbol else hr["cost"]) for hr in h_rows)
        _insert_snapshot(conn, user_id, ts, new_cash, pos_val, new_realized)

        row = conn.execute("SELECT * FROM trades WHERE id=?", (trade_id,)).fetchone()
    out = {**_trade_dict(row), "replayed": False}
    if bracket_orders:
        out["bracket_orders"] = bracket_orders
    return out


def create_pending_order(
    conn: sqlite3.Connection,
    user_id: int,
    symbol: str,
    side: str,
    order_type: str,
    qty: Decimal,
    trigger_price_usd: Decimal,
    strategy: str = "MANUAL",
    note: str = "",
) -> dict:
    qty_u = to_micro(qty)
    trig_u = to_micro(trigger_price_usd)
    if qty_u <= 0:
        raise ApiError(422, "bad_quantity", "Quantity must be at least 0.000001.")
    if trig_u <= 0:
        raise ApiError(422, "bad_price", "Trigger price must be greater than $0.")
    if order_type in ("STOP_LOSS", "TAKE_PROFIT") and side != "SELL":
        raise ApiError(422, "invalid_order_type",
                       "STOP_LOSS and TAKE_PROFIT are protective SELL orders; use LIMIT for dip buys.")
    ts = now_iso()
    with tx(conn):
        cur = conn.execute(
            """INSERT INTO pending_orders (user_id, symbol, side, order_type, qty, trigger_price, status,
                                           strategy, note, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, 'OPEN', ?, ?, ?, ?)""",
            (user_id, symbol, side, order_type, qty_u, trig_u, _clean_strategy(strategy), _clean_note(note), ts, ts),
        )
        row = conn.execute("SELECT * FROM pending_orders WHERE id=?", (cur.lastrowid,)).fetchone()
    return _pending_dict(row)


def list_pending_orders(conn: sqlite3.Connection, user_id: int, status: Optional[str] = None) -> List[dict]:
    if status:
        rows = conn.execute(
            "SELECT * FROM pending_orders WHERE user_id=? AND status=? ORDER BY id DESC",
            (user_id, status.upper()),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM pending_orders WHERE user_id=? ORDER BY id DESC LIMIT 100",
            (user_id,),
        ).fetchall()
    return [_pending_dict(r) for r in rows]


def cancel_pending_order(conn: sqlite3.Connection, user_id: int, order_id: int) -> dict:
    with tx(conn):
        row = conn.execute("SELECT * FROM pending_orders WHERE id=? AND user_id=?", (order_id, user_id)).fetchone()
        if not row:
            raise ApiError(404, "order_not_found", "Pending order not found.")
        if row["status"] != "OPEN":
            raise ApiError(409, "order_not_open", f"Order is already {row['status']}.")
        conn.execute(
            "UPDATE pending_orders SET status='CANCELLED', updated_at=? WHERE id=? AND user_id=?",
            (now_iso(), order_id, user_id),
        )
        updated = conn.execute("SELECT * FROM pending_orders WHERE id=?", (order_id,)).fetchone()
    return _pending_dict(updated)


def _should_trigger(order: sqlite3.Row, cur_price_u: int) -> bool:
    otype = order["order_type"]
    side = order["side"]
    trig = order["trigger_price"]
    if otype == "LIMIT" and side == "BUY":
        return cur_price_u <= trig
    if otype == "LIMIT" and side == "SELL":
        return cur_price_u >= trig
    if otype == "TAKE_PROFIT" and side == "SELL":
        return cur_price_u >= trig
    if otype == "STOP_LOSS" and side == "SELL":
        return cur_price_u <= trig
    return False


def evaluate_pending_orders(conn: sqlite3.Connection, market: MarketData, user_id: int) -> dict:
    open_rows = conn.execute(
        "SELECT * FROM pending_orders WHERE user_id=? AND status='OPEN' ORDER BY id ASC",
        (user_id,),
    ).fetchall()
    if not open_rows:
        return {"checked": 0, "filled": [], "rejected": [], "still_open": []}

    # Fetch all quotes BEFORE acquiring any write lock.
    live_prices: Dict[str, int] = {}
    for sym in {r["symbol"] for r in open_rows}:
        try:
            q = market.quote(sym)
            rate = market.usd_rate(q.currency)
            if q.price.is_finite() and rate.is_finite() and q.price > 0 and rate > 0:
                p_u = to_micro(q.price * rate)
                if p_u > 0:
                    live_prices[sym] = p_u
        except ApiError:
            continue

    filled: List[dict] = []
    rejected: List[dict] = []
    still_open: List[dict] = []

    for r in open_rows:
        cur_p = live_prices.get(r["symbol"])
        if cur_p is None or not _should_trigger(r, cur_p):
            still_open.append(_pending_dict(r))
            continue

        qty_dec = Decimal(r["qty"]) / Decimal(MICRO)
        try:
            trade = place_order(
                conn,
                market,
                user_id,
                f"pending-{r['id']}",
                r["symbol"],
                r["side"],
                qty_dec,
                strategy=r["order_type"],
                note=r["note"] or f"Triggered {r['order_type']} #{r['id']}",
            )
            with tx(conn):
                conn.execute(
                    """UPDATE pending_orders SET status='FILLED', filled_trade_id=?, updated_at=?
                       WHERE id=? AND user_id=? AND status='OPEN'""",
                    (trade["id"], now_iso(), r["id"], user_id),
                )
                updated = conn.execute("SELECT * FROM pending_orders WHERE id=?", (r["id"],)).fetchone()
            filled.append({"order": _pending_dict(updated), "trade": trade})
        except ApiError as exc:
            with tx(conn):
                conn.execute(
                    """UPDATE pending_orders SET status='REJECTED', reject_reason=?, updated_at=?
                       WHERE id=? AND user_id=? AND status='OPEN'""",
                    (exc.message[:240], now_iso(), r["id"], user_id),
                )
                updated = conn.execute("SELECT * FROM pending_orders WHERE id=?", (r["id"],)).fetchone()
            rejected.append(_pending_dict(updated))

    return {"checked": len(open_rows), "filled": filled, "rejected": rejected, "still_open": still_open}


def account_summary(conn: sqlite3.Connection, user_id: int) -> dict:
    a = conn.execute("SELECT * FROM accounts WHERE user_id=?", (user_id,)).fetchone()
    return {"cash_usd": fmt(a["cash"]), "starting_cash_usd": fmt(a["starting_cash"]),
            "realized_pnl_usd": fmt(a["realized_pnl"])}


def portfolio(conn: sqlite3.Connection, market: MarketData, user_id: int) -> dict:
    a = conn.execute("SELECT * FROM accounts WHERE user_id=?", (user_id,)).fetchone()
    rows = conn.execute("SELECT symbol, qty, cost FROM holdings WHERE user_id=? ORDER BY symbol", (user_id,)).fetchall()
    positions: List[dict] = []
    value_total = 0
    all_priced = True
    for r in rows:
        try:
            q = market.quote(r["symbol"])
            rate = market.usd_rate(q.currency)
            if not (q.price.is_finite() and rate.is_finite()):
                raise ApiError(503, "bad_price", "bad price")
            price = to_micro(q.price * rate)
            value, priced = r["qty"] * price // MICRO, True
        except ApiError:
            price, value, priced = None, r["cost"], False      # fall back to cost, and say so
            all_priced = False
        value_total += value
        avg_cost = r["cost"] * MICRO // r["qty"]
        unreal = value - r["cost"]
        ret_pct = ((value / r["cost"]) - 1.0) * 100.0 if r["cost"] > 0 else 0.0
        positions.append({"symbol": r["symbol"], "qty": fmt(r["qty"]), "avg_cost_usd": fmt(avg_cost),
                          "price_usd": fmt(price) if price else None, "value_usd": fmt(value),
                          "unrealized_pnl_usd": fmt(unreal), "return_pct": f"{ret_pct:.2f}", "priced": priced})
    equity = a["cash"] + value_total
    if all_priced:
        last_snap = conn.execute(
            "SELECT cash, equity FROM equity_snapshots WHERE user_id=? ORDER BY id DESC LIMIT 1",
            (user_id,),
        ).fetchone()
        if not last_snap or abs(equity - last_snap["equity"]) >= 10_000 or a["cash"] != last_snap["cash"]:
            with tx(conn):
                _insert_snapshot(conn, user_id, now_iso(), a["cash"], value_total, a["realized_pnl"])
    return {"cash_usd": fmt(a["cash"]), "positions_value_usd": fmt(value_total), "equity_usd": fmt(equity),
            "total_return_pct": f"{(equity / a['starting_cash'] - 1) * 100:.2f}",
            "realized_pnl_usd": fmt(a["realized_pnl"]), "positions": positions}


def portfolio_analytics(conn: sqlite3.Connection, market: MarketData, user_id: int) -> dict:
    port = portfolio(conn, market, user_id)
    trades = conn.execute("SELECT side, realized, total FROM trades WHERE user_id=? ORDER BY id ASC", (user_id,)).fetchall()
    buys = sum(1 for t in trades if t["side"] == "BUY")
    sells = [t for t in trades if t["side"] == "SELL"]
    wins = [t["realized"] for t in sells if t["realized"] > 0]
    losses = [abs(t["realized"]) for t in sells if t["realized"] < 0]
    win_rate = (len(wins) / len(sells) * 100.0) if sells else 0.0
    sum_wins = sum(wins)
    sum_losses = sum(losses)
    profit_factor: Optional[float]
    if sum_losses > 0:
        profit_factor = round(sum_wins / sum_losses, 2)
    elif sum_wins > 0:
        profit_factor = None
    else:
        profit_factor = 0.0

    avg_win = (sum_wins // len(wins)) if wins else 0
    avg_loss = -(sum_losses // len(losses)) if losses else 0
    best_trade = max((t["realized"] for t in sells), default=0)
    worst_trade = min((t["realized"] for t in sells), default=0)

    snaps = conn.execute(
        "SELECT created_at, cash, positions_value, equity, realized_pnl FROM equity_snapshots WHERE user_id=? ORDER BY id ASC",
        (user_id,),
    ).fetchall()
    peak = 0
    max_dd_pct = 0.0
    curve = []
    for s in snaps:
        eq = s["equity"]
        if eq > peak:
            peak = eq
        if peak > 0:
            dd = (eq / peak - 1.0) * 100.0
            if dd < max_dd_pct:
                max_dd_pct = dd
        curve.append({
            "time": s["created_at"],
            "equity_usd": round(eq / MICRO, 2),
            "cash_usd": round(s["cash"] / MICRO, 2),
            "positions_value_usd": round(s["positions_value"] / MICRO, 2),
        })

    eq_f = float(port["equity_usd"])
    pos_f = float(port["positions_value_usd"])
    exposure_pct = round((pos_f / eq_f * 100.0) if eq_f > 0 else 0.0, 2)
    unrealized_total = sum(Decimal(p["unrealized_pnl_usd"]) for p in port["positions"])

    return {
        "portfolio": port,
        "unrealized_pnl_usd": f"{unrealized_total:.6f}",
        "exposure_pct": exposure_pct,
        "total_trades": len(trades),
        "buy_count": buys,
        "sell_count": len(sells),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": round(win_rate, 1),
        "profit_factor": profit_factor,
        "avg_win_usd": fmt(avg_win),
        "avg_loss_usd": fmt(avg_loss),
        "best_trade_usd": fmt(best_trade),
        "worst_trade_usd": fmt(worst_trade),
        "max_drawdown_pct": round(max_dd_pct, 2),
        "equity_curve": curve,
        "reconcile": reconcile(conn, user_id),
    }


def list_trades(conn: sqlite3.Connection, user_id: int, limit: int, before_id: Optional[int]) -> dict:
    rows = conn.execute("SELECT * FROM trades WHERE user_id=? AND id < ? ORDER BY id DESC LIMIT ?",
                        (user_id, before_id or 2**62, limit + 1)).fetchall()
    page = rows[:limit]
    return {"trades": [_trade_dict(r) for r in page], "next_before_id": page[-1]["id"] if len(rows) > limit else None}


def reset_account(conn: sqlite3.Connection, user_id: int) -> None:
    with tx(conn):
        a = conn.execute("SELECT starting_cash FROM accounts WHERE user_id=?", (user_id,)).fetchone()
        conn.execute("DELETE FROM pending_orders WHERE user_id=?", (user_id,))
        conn.execute("DELETE FROM holdings WHERE user_id=?", (user_id,))
        conn.execute("DELETE FROM trades WHERE user_id=?", (user_id,))
        conn.execute("DELETE FROM equity_snapshots WHERE user_id=?", (user_id,))
        conn.execute("UPDATE accounts SET cash=starting_cash, realized_pnl=0 WHERE user_id=?", (user_id,))
        _insert_snapshot(conn, user_id, now_iso(), a["starting_cash"], 0, 0)


def reconcile(conn: sqlite3.Connection, user_id: int) -> dict:
    """Cash must equal starting cash plus the ledger. A mismatch means a bug or tampering."""
    a = conn.execute("SELECT starting_cash, cash FROM accounts WHERE user_id=?", (user_id,)).fetchone()
    s = conn.execute("""SELECT COALESCE(SUM(CASE side WHEN 'SELL' THEN total ELSE -total END), 0) AS net
                        FROM trades WHERE user_id=?""", (user_id,)).fetchone()
    expected = a["starting_cash"] + s["net"]
    return {"ok": expected == a["cash"], "expected_cash_usd": fmt(expected), "actual_cash_usd": fmt(a["cash"])}


def list_watchlist(conn: sqlite3.Connection, user_id: int) -> List[str]:
    rows = conn.execute("SELECT symbol FROM watchlists WHERE user_id=? ORDER BY created_at ASC, symbol ASC",
                        (user_id,)).fetchall()
    return [r["symbol"] for r in rows]


def add_watchlist(conn: sqlite3.Connection, user_id: int, symbol: str) -> List[str]:
    with tx(conn):
        conn.execute(
            "INSERT OR IGNORE INTO watchlists (user_id, symbol, created_at) VALUES (?, ?, ?)",
            (user_id, symbol, now_iso()),
        )
    return list_watchlist(conn, user_id)


def remove_watchlist(conn: sqlite3.Connection, user_id: int, symbol: str) -> List[str]:
    with tx(conn):
        conn.execute("DELETE FROM watchlists WHERE user_id=? AND symbol=?", (user_id, symbol))
    return list_watchlist(conn, user_id)


def import_legacy_db(conn: sqlite3.Connection, user_id: int, legacy_db_path: str) -> dict:
    if not os.path.exists(legacy_db_path):
        raise ApiError(404, "legacy_not_found", "No legacy paper_trading.db found to import.")
    if conn.execute("SELECT 1 FROM trades WHERE user_id=?", (user_id,)).fetchone():
        raise ApiError(409, "already_has_trades", "Account already has trades; reset account first before importing.")

    old = sqlite3.connect(f"file:{legacy_db_path}?mode=ro", uri=True)
    try:
        acc_row = old.execute("SELECT cash, realized_pnl FROM account WHERE id=1").fetchone()
        if not acc_row:
            raise ApiError(404, "legacy_empty", "Legacy database has no account record.")
        cash, realized = acc_row
        holdings = old.execute("SELECT symbol, qty, avg_price FROM holdings WHERE qty > 0").fetchall()
        trades = old.execute("SELECT id, timestamp, symbol, side, qty, price, total FROM trades ORDER BY id").fetchall()
    finally:
        old.close()

    net = sum((to_micro(Decimal(repr(t[6]))) if t[3] == "SELL" else -to_micro(Decimal(repr(t[6])))) for t in trades)
    cash_u = to_micro(Decimal(repr(cash)))
    start = cash_u - net
    if start <= 0:
        raise ApiError(422, "legacy_invalid", "Legacy data does not add up (derived starting cash <= 0).")

    ts_now = now_iso()
    with tx(conn):
        conn.execute("DELETE FROM holdings WHERE user_id=?", (user_id,))
        conn.execute("DELETE FROM equity_snapshots WHERE user_id=?", (user_id,))
        conn.execute("UPDATE accounts SET starting_cash=?, cash=?, realized_pnl=? WHERE user_id=?",
                     (start, cash_u, to_micro(Decimal(repr(realized))), user_id))
        pos_val = 0
        for sym, qty, avg in holdings:
            q = to_micro(Decimal(repr(qty)))
            cost = q * to_micro(Decimal(repr(avg))) // MICRO
            pos_val += cost
            conn.execute("INSERT INTO holdings (user_id, symbol, qty, cost) VALUES (?, ?, ?, ?)",
                         (user_id, sym, q, cost))
        for tid, ts, sym, side, qty, price, total in trades:
            conn.execute(
                """INSERT INTO trades (user_id, idem_key, req_hash, created_at, symbol, side, qty, price, total,
                                       realized, quote_currency, fx_rate, strategy, note)
                   VALUES (?, ?, 'legacy', ?, ?, ?, ?, ?, ?, 0, 'USD', '1', 'LEGACY', 'Imported from paper_trading.db')""",
                (user_id, f"legacy-{tid}", ts.replace(" ", "T") + "Z", sym, side, to_micro(Decimal(repr(qty))),
                 to_micro(Decimal(repr(price))), to_micro(Decimal(repr(total)))),
            )
        _insert_snapshot(conn, user_id, ts_now, cash_u, pos_val, to_micro(Decimal(repr(realized))))
    return {"imported_trades": len(trades), "imported_holdings": len(holdings), "starting_cash_usd": fmt(start)}
