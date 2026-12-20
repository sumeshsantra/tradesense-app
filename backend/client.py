"""Thin client for Streamlit (or anything else) to talk to the API."""
from __future__ import annotations

import uuid
from typing import Optional

import requests


class ApiFailure(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code = status, code


class TradingClient:
    def __init__(self, base_url: str = "http://127.0.0.1:8000", token: Optional[str] = None, timeout: float = 15.0):
        self.base, self.token, self.timeout = base_url.rstrip("/"), token, timeout

    def _call(self, method: str, path: str, **kw):
        headers = kw.pop("headers", {})
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        r = requests.request(method, self.base + path, headers=headers, timeout=self.timeout, **kw)
        if r.status_code >= 400:
            e = r.json().get("error", {})
            raise ApiFailure(r.status_code, e.get("code", "error"), e.get("message", r.text))
        return r.json() if r.content else None

    def register(self, u, p): return self._call("POST", "/auth/register", json={"username": u, "password": p})

    def login(self, u, p):
        self.token = self._call("POST", "/auth/login", json={"username": u, "password": p})["token"]
        return self.token

    def quote(self, symbol): return self._call("GET", f"/quote/{symbol}")
    def account(self): return self._call("GET", "/account")
    def portfolio(self): return self._call("GET", "/portfolio")
    def analytics(self): return self._call("GET", "/analytics")
    def reconcile(self): return self._call("GET", "/account/reconcile")
    def trades(self, limit=50, before_id=None):
        return self._call("GET", "/trades", params={"limit": limit, **({"before_id": before_id} if before_id else {})})

    def order(
        self,
        symbol: str,
        side: str,
        qty: float,
        idempotency_key: Optional[str] = None,
        strategy: str = "MANUAL",
        note: str = "",
        stop_loss_usd: Optional[float] = None,
        take_profit_usd: Optional[float] = None,
    ):
        """Create the key ONCE per user click (e.g. in st.session_state) and reuse it on retries."""
        payload = {"symbol": symbol, "side": side, "qty": str(qty), "strategy": strategy, "note": note}
        if stop_loss_usd is not None:
            payload["stop_loss_usd"] = str(stop_loss_usd)
        if take_profit_usd is not None:
            payload["take_profit_usd"] = str(take_profit_usd)
        return self._call("POST", "/orders", json=payload,
                          headers={"Idempotency-Key": idempotency_key or uuid.uuid4().hex})

    def pending_orders(self, status: Optional[str] = None):
        return self._call("GET", "/orders/pending", params={"status": status} if status else None)

    def create_pending_order(
        self,
        symbol: str,
        side: str,
        order_type: str,
        qty: float,
        trigger_price_usd: float,
        strategy: str = "MANUAL",
        note: str = "",
    ):
        return self._call("POST", "/orders/pending", json={
            "symbol": symbol,
            "side": side,
            "order_type": order_type,
            "qty": str(qty),
            "trigger_price_usd": str(trigger_price_usd),
            "strategy": strategy,
            "note": note,
        })

    def cancel_pending_order(self, order_id: int):
        return self._call("DELETE", f"/orders/pending/{order_id}")

    def evaluate_pending_orders(self):
        return self._call("POST", "/orders/pending/evaluate")

    def watchlist(self):
        return self._call("GET", "/watchlist")

    def add_watchlist(self, symbol: str):
        return self._call("POST", "/watchlist", json={"symbol": symbol})

    def remove_watchlist(self, symbol: str):
        return self._call("DELETE", f"/watchlist/{symbol}")

    def reset(self): return self._call("POST", "/account/reset", json={"confirm": True})
