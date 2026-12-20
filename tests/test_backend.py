import threading
import uuid
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from backend import db, service
from backend.errors import ApiError
from backend.main import create_app
from backend.market import Quote


class FakeMarket:
    def __init__(self):
        self.prices = {"AAPL": ("200", "USD"), "RELIANCE.NS": ("2500", "INR"), "BAD": ("nan", "USD")}
        self.rates = {"USD": Decimal(1), "INR": Decimal("0.0125")}

    def quote(self, symbol):
        if symbol not in self.prices:
            raise ApiError(404, "unknown_symbol", "nope")
        p, c = self.prices[symbol]
        return Quote(symbol, Decimal(p), c, 0.0)

    def usd_rate(self, cur):
        return self.rates[cur]


@pytest.fixture
def env(tmp_path):
    m = FakeMarket()
    app = create_app(str(tmp_path / "t.db"), m, rate_limits=False)
    return TestClient(app), m, str(tmp_path / "t.db")


def signup(c, name="alice"):
    assert c.post("/auth/register", json={"username": name, "password": "correct horse"}).status_code == 201
    tok = c.post("/auth/login", json={"username": name, "password": "correct horse"}).json()["token"]
    return {"Authorization": f"Bearer {tok}"}


def order(c, h, sym="AAPL", side="BUY", qty="1", key=None):
    return c.post("/orders", json={"symbol": sym, "side": side, "qty": qty},
                  headers={**h, "Idempotency-Key": key or uuid.uuid4().hex})


def test_health_and_auth_required(env):
    c, _, _ = env
    assert c.get("/health").json()["status"] == "ok"
    assert c.get("/account").status_code == 401
    assert c.get("/account", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_buy_sell_round_trip_and_reconcile(env):
    c, m, _ = env
    h = signup(c)
    assert order(c, h, qty="10").status_code == 201
    m.prices["AAPL"] = ("210", "USD")
    r = order(c, h, side="SELL", qty="4").json()
    assert r["realized_pnl_usd"] == "40.000000"
    assert c.get("/account").status_code == 401
    acct = c.get("/account", headers=h).json()
    assert acct["cash_usd"] == "98840.000000" and acct["realized_pnl_usd"] == "40.000000"
    assert c.get("/account/reconcile", headers=h).json()["ok"] is True
    p = c.get("/portfolio", headers=h).json()
    assert p["positions"][0]["qty"] == "6.000000" and p["equity_usd"] == "100100.000000"


def test_foreign_currency_converted_to_usd(env):
    c, _, _ = env
    h = signup(c)
    t = order(c, h, "RELIANCE.NS", qty="2").json()
    assert t["price_usd"] == "31.250000" and t["quote_currency"] == "INR"
    assert c.get("/account", headers=h).json()["cash_usd"] == "99937.500000"


def test_rejections(env):
    c, m, _ = env
    h = signup(c)
    assert order(c, h, qty="1000000").json()["error"]["code"] == "insufficient_cash"
    assert order(c, h, side="SELL").json()["error"]["code"] == "insufficient_holdings"
    assert order(c, h, qty="0").status_code == 422
    assert order(c, h, qty="-1").status_code == 422
    assert order(c, h, qty="nan").status_code == 422
    assert order(c, h, sym="NOPE").json()["error"]["code"] == "unknown_symbol"
    assert order(c, h, sym="DROP TABLE;").json()["error"]["code"] == "invalid_symbol"
    assert order(c, h, sym="BAD").json()["error"]["code"] == "bad_price"
    assert c.post("/orders", json={"symbol": "AAPL", "side": "BUY", "qty": "1"}, headers=h).json()["error"]["code"] == "idempotency_key_required"
    assert c.get("/account/reconcile", headers=h).json()["ok"] is True


def test_replay_returns_same_trade_and_charges_once(env):
    c, _, _ = env
    h = signup(c)
    a = order(c, h, key="key-12345678")
    b = order(c, h, key="key-12345678")
    assert a.status_code == 201 and b.status_code == 200
    assert a.json()["id"] == b.json()["id"] and b.json()["replayed"] is True
    assert c.get("/account", headers=h).json()["cash_usd"] == "99800.000000"
    conflict = order(c, h, qty="2", key="key-12345678")
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "idempotency_key_conflict"


def test_users_are_isolated(env):
    c, _, _ = env
    a, b = signup(c, "alice"), signup(c, "bobby")
    order(c, a, qty="5")
    assert c.get("/trades", headers=b).json()["trades"] == []
    assert c.get("/portfolio", headers=b).json()["positions"] == []
    assert order(c, b, side="SELL", qty="1").json()["error"]["code"] == "insufficient_holdings"


def test_concurrent_orders_never_overspend(env):
    _, m, path = env
    conn = db.connect(path)
    uid = service.register(conn, "racer", "correct horse")
    results = []

    def go():
        cn = db.connect(path)
        try:
            service.place_order(cn, m, uid, uuid.uuid4().hex, "AAPL", "BUY", Decimal("100"))   # $20,000 each
            results.append("ok")
        except ApiError as e:
            results.append(e.code)
        finally:
            cn.close()

    ts = [threading.Thread(target=go) for _ in range(12)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert results.count("ok") == 5 and results.count("insufficient_cash") == 7   # exactly $100k of buys fit
    assert service.reconcile(conn, uid)["ok"]


def test_pagination_and_reset(env):
    c, _, _ = env
    h = signup(c)
    for _ in range(5):
        order(c, h)
    p1 = c.get("/trades?limit=2", headers=h).json()
    p2 = c.get(f"/trades?limit=2&before_id={p1['next_before_id']}", headers=h).json()
    assert len(p1["trades"]) == 2 and len(p2["trades"]) == 2
    assert {t["id"] for t in p1["trades"]}.isdisjoint({t["id"] for t in p2["trades"]})
    assert c.post("/account/reset", json={}, headers=h).status_code == 400
    assert c.post("/account/reset", json={"confirm": True}, headers=h).json()["cash_usd"] == "100000.000000"
    assert c.get("/trades", headers=h).json()["trades"] == []


def test_login_failures_and_duplicate_user(env):
    c, _, _ = env
    signup(c)
    assert c.post("/auth/register", json={"username": "ALICE", "password": "correct horse"}).status_code == 409
    assert c.post("/auth/login", json={"username": "alice", "password": "wrong pass!"}).status_code == 401
    assert c.post("/auth/login", json={"username": "ghost", "password": "wrong pass!"}).status_code == 401


def test_schema_blocks_negative_cash(env):
    _, _, path = env
    conn = db.connect(path)
    uid = service.register(conn, "carol", "correct horse")
    import sqlite3
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE accounts SET cash=-1 WHERE user_id=?", (uid,))


def test_rate_limit_on_login(tmp_path):
    c = TestClient(create_app(str(tmp_path / "r.db"), FakeMarket(), rate_limits=True))
    codes = [c.post("/auth/login", json={"username": "x_user", "password": "whatever1"}).status_code for _ in range(12)]
    assert codes[:10] == [401] * 10 and codes[10] == 429


def test_metrics_endpoint(env):
    c, _, _ = env
    c.get("/health")
    assert 'route="/health"' in c.get("/metrics").text
