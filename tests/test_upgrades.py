from decimal import Decimal
import math
import uuid

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend import db, hub
from backend.errors import ApiError
from backend.main import create_app
from backend.market import Quote


class FakeMarket:
    def __init__(self):
        self.prices = {"AAPL": ("200", "USD"), "RELIANCE.NS": ("2500", "INR")}
        self.rates = {"USD": Decimal(1), "INR": Decimal("0.0125")}

    def quote(self, symbol):
        if symbol not in self.prices:
            raise ApiError(404, "unknown_symbol", "nope")
        p, c = self.prices[symbol]
        return Quote(symbol, Decimal(p), c, 0.0)

    def usd_rate(self, cur):
        return self.rates[cur]


def signup(c, name="alice"):
    assert c.post("/auth/register", json={"username": name, "password": "correct horse"}).status_code == 201
    tok = c.post("/auth/login", json={"username": name, "password": "correct horse"}).json()["token"]
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture
def env(tmp_path):
    m = FakeMarket()
    app = create_app(str(tmp_path / "up.db"), m, rate_limits=False)
    return TestClient(app), m, str(tmp_path / "up.db")


def _synthetic_ohlcv(n: int = 240) -> pd.DataFrame:
    dates = pd.date_range("2025-01-01", periods=n, freq="B")
    rng = np.random.default_rng(7)
    rets = rng.normal(0.001, 0.015, size=n)
    close = 100.0 * np.cumprod(1.0 + rets)
    high = close * (1.0 + rng.uniform(0.002, 0.02, size=n))
    low = close * (1.0 - rng.uniform(0.002, 0.02, size=n))
    open_ = np.roll(close, 1)
    open_[0] = close[0] * 0.995
    vol = rng.uniform(1_000_000, 5_000_000, size=n)
    return pd.DataFrame({"Open": open_, "High": high, "Low": low, "Close": close, "Volume": vol}, index=dates)


def test_schema_v1_migrates_to_v2(tmp_path):
    path = str(tmp_path / "legacy_v1.db")
    conn = db.connect(path)
    conn.executescript(db.SCHEMA_V1)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
    conn.execute("INSERT INTO users (id, username, pw_hash, created_at) VALUES (1, 'alice', 'h', '2026-01-01T00:00:00Z')")
    conn.execute("INSERT INTO accounts (user_id, starting_cash, cash) VALUES (1, 100000000000, 99800000000)")
    conn.execute(
        """INSERT INTO trades (user_id, idem_key, req_hash, created_at, symbol, side, qty, price, total,
                               realized, quote_currency, fx_rate)
           VALUES (1, 'k1', 'r1', '2026-01-01T00:00:00Z', 'AAPL', 'BUY', 1000000, 200000000, 200000000, 0, 'USD', '1')"""
    )

    ver = db.migrate(conn)
    assert ver == 2
    t = conn.execute("SELECT strategy, note FROM trades WHERE idem_key='k1'").fetchone()
    assert t["strategy"] == "MANUAL" and t["note"] == ""
    tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    assert {"pending_orders", "equity_snapshots", "watchlists"}.issubset(tables)
    conn.close()


def test_bracket_order_creates_sl_and_tp_and_triggers(env):
    c, m, _ = env
    h = signup(c)

    # Invalid brackets are rejected cleanly
    bad_sl = c.post(
        "/orders",
        json={"symbol": "AAPL", "side": "BUY", "qty": "2", "stop_loss_usd": "210"},
        headers={**h, "Idempotency-Key": uuid.uuid4().hex},
    )
    assert bad_sl.status_code == 422 and bad_sl.json()["error"]["code"] == "invalid_bracket"

    bad_tp = c.post(
        "/orders",
        json={"symbol": "AAPL", "side": "BUY", "qty": "2", "take_profit_usd": "190"},
        headers={**h, "Idempotency-Key": uuid.uuid4().hex},
    )
    assert bad_tp.status_code == 422 and bad_tp.json()["error"]["code"] == "invalid_bracket"

    # Valid bracket buy
    ok = c.post(
        "/orders",
        json={
            "symbol": "AAPL",
            "side": "BUY",
            "qty": "2",
            "strategy": "AI_CONSENSUS",
            "note": "Test bracket",
            "stop_loss_usd": "180",
            "take_profit_usd": "240",
        },
        headers={**h, "Idempotency-Key": uuid.uuid4().hex},
    )
    assert ok.status_code == 201
    data = ok.json()
    assert data["strategy"] == "AI_CONSENSUS"
    assert len(data["bracket_orders"]) == 2

    # Price still 200 -> neither triggers
    ev0 = c.post("/orders/pending/evaluate", headers=h).json()
    assert ev0["checked"] == 2 and len(ev0["filled"]) == 0

    # Price rallies to 245 -> TP fills
    m.prices["AAPL"] = ("245", "USD")
    ev1 = c.post("/orders/pending/evaluate", headers=h).json()
    assert len(ev1["filled"]) == 1
    assert ev1["filled"][0]["trade"]["realized_pnl_usd"] == "90.000000"
    assert c.get("/account/reconcile", headers=h).json()["ok"] is True

    # If price drops to 175 later, remaining SL rejects cleanly because shares are already sold
    m.prices["AAPL"] = ("175", "USD")
    ev2 = c.post("/orders/pending/evaluate", headers=h).json()
    assert len(ev2["rejected"]) == 1
    assert ev2["rejected"][0]["status"] == "REJECTED"


def test_limit_buy_evaluate_and_cancel(env):
    c, m, _ = env
    h = signup(c)

    p1 = c.post(
        "/orders/pending",
        json={"symbol": "AAPL", "side": "BUY", "order_type": "LIMIT", "qty": "3", "trigger_price_usd": "185"},
        headers=h,
    )
    assert p1.status_code == 201
    p2 = c.post(
        "/orders/pending",
        json={"symbol": "AAPL", "side": "BUY", "order_type": "LIMIT", "qty": "1", "trigger_price_usd": "170"},
        headers=h,
    )
    assert p2.status_code == 201
    oid2 = p2.json()["id"]

    # Cancel p2
    assert c.delete(f"/orders/pending/{oid2}", headers=h).json()["status"] == "CANCELLED"
    assert c.delete(f"/orders/pending/{oid2}", headers=h).status_code == 409

    # Drop price to 180 -> p1 triggers
    m.prices["AAPL"] = ("180", "USD")
    ev = c.post("/orders/pending/evaluate", headers=h).json()
    assert len(ev["filled"]) == 1
    assert ev["filled"][0]["trade"]["price_usd"] == "180.000000"
    assert c.get("/account/reconcile", headers=h).json()["ok"] is True


def test_portfolio_analytics_and_watchlist(env):
    c, m, _ = env
    h = signup(c, "quant1")
    h2 = signup(c, "quant2")

    # Trade 1: win (+$50)
    c.post("/orders", json={"symbol": "AAPL", "side": "BUY", "qty": "5"}, headers={**h, "Idempotency-Key": uuid.uuid4().hex})
    m.prices["AAPL"] = ("210", "USD")
    c.post("/orders", json={"symbol": "AAPL", "side": "SELL", "qty": "5"}, headers={**h, "Idempotency-Key": uuid.uuid4().hex})

    # Trade 2: loss (-$25)
    c.post("/orders", json={"symbol": "AAPL", "side": "BUY", "qty": "5"}, headers={**h, "Idempotency-Key": uuid.uuid4().hex})
    m.prices["AAPL"] = ("205", "USD")
    c.post("/orders", json={"symbol": "AAPL", "side": "SELL", "qty": "5"}, headers={**h, "Idempotency-Key": uuid.uuid4().hex})

    an = c.get("/analytics", headers=h).json()
    assert an["wins"] == 1 and an["losses"] == 1
    assert an["win_rate_pct"] == 50.0
    assert an["profit_factor"] == 2.0
    assert len(an["equity_curve"]) >= 4
    assert an["reconcile"]["ok"] is True

    # Watchlist CRUD & isolation
    wl1 = c.post("/watchlist", json={"symbol": "TSLA"}, headers=h).json()["symbols"]
    assert "TSLA" in wl1
    wl2 = c.get("/watchlist", headers=h2).json()["symbols"]
    assert "TSLA" not in wl2
    wl1_after = c.delete("/watchlist/TSLA", headers=h).json()["symbols"]
    assert "TSLA" not in wl1_after


def test_hub_endpoints_and_frontend_served(env, monkeypatch):
    c, _, _ = env
    df = _synthetic_ohlcv(240)
    monkeypatch.setattr(hub, "_get_df", lambda symbol, interval: (df, "SyntheticTestFeed", 1700000000.0, False))
    monkeypatch.setattr(hub.market_data, "fetch_quote", lambda sym, raw_df=None: {
        "symbol": sym,
        "price": float(df["Close"].iloc[-1]),
        "change_pct": 1.25,
        "volume": float(df["Volume"].iloc[-1]),
        "market_cap": 1_000_000_000.0,
        "currency": "USD",
        "source": "Synthetic",
    })

    # Frontend static files
    root = c.get("/")
    assert root.status_code == 200 and "AI MARKET HUB" in root.text
    assert c.get("/styles.css").status_code == 200
    assert c.get("/app.js").status_code == 200

    # Hub endpoints
    assert len(c.get("/api/search?q=AAPL").json()["items"]) >= 1

    hist = c.get("/api/history?symbol=AAPL&interval=1d")
    assert hist.status_code == 200
    hj = hist.json()
    assert hj["rows"] == 240 and len(hj["candles"]) == 240
    assert math.isfinite(hj["quote"]["price_usd"])

    sig = c.get("/api/signals?symbol=AAPL&interval=1d")
    assert sig.status_code == 200 and "trend" in sig.json()

    smc = c.get("/api/smc?symbol=AAPL&interval=1d")
    assert smc.status_code == 200 and "fibs" in smc.json() and "trade_plan" in smc.json()

    pred = c.get("/api/predict?symbol=AAPL&interval=1d&test_pct=20")
    assert pred.status_code == 200
    pj = pred.json()
    assert len(pj["models"]) == 6
    assert "suggested_sl_usd" in pj["trade_signal"]

    bt = c.get("/api/backtest?symbol=AAPL&interval=1d")
    assert bt.status_code == 200 and len(bt.json()["equity_curve"]) > 10

    sc = c.get("/api/scanner?market=US")
    assert sc.status_code == 200 and len(sc.json()["items"]) >= 1

    tk = c.get("/api/ticker")
    assert tk.status_code == 200 and len(tk.json()["items"]) >= 1
