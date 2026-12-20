"""Price and FX provider. Quotes are fetched by the server, never trusted from clients."""
from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Dict, Protocol, Tuple

from .errors import ApiError


@dataclass(frozen=True)
class Quote:
    symbol: str
    price: Decimal      # in `currency`
    currency: str
    fetched_at: float


class MarketData(Protocol):
    def quote(self, symbol: str) -> Quote: ...
    def usd_rate(self, currency: str) -> Decimal: ...   # USD per 1 unit of currency


class YahooMarket:
    """yfinance-backed provider with a short TTL cache."""

    def __init__(self, ttl: float = 15.0):
        self.ttl = ttl
        self._cache: Dict[str, Tuple[float, object]] = {}
        self._lock = threading.Lock()

    def _cached(self, key: str, loader):
        now = time.monotonic()
        with self._lock:
            hit = self._cache.get(key)
            if hit and now - hit[0] < self.ttl:
                return hit[1]
        value = loader()
        with self._lock:
            self._cache[key] = (now, value)
        return value

    @staticmethod
    def _binance_price(ticker: str) -> Tuple[float, str] | None:
        s = ticker.upper().strip().replace("/", "-")
        if not (s.endswith("-USD") or s.endswith("-USDT")):
            return None
        pair = (s[:-5] if s.endswith("-USDT") else s[:-4]) + "USDT"
        try:
            import requests
            r = requests.get("https://api.binance.com/api/v3/ticker/price", params={"symbol": pair}, timeout=5)
            if r.ok:
                p = float(r.json().get("price", 0))
                if math.isfinite(p) and p > 0:
                    return p, "USD"
        except Exception:
            pass
        return None

    @staticmethod
    def _last_price(ticker: str) -> Tuple[float, str]:
        crypto = YahooMarket._binance_price(ticker)
        if crypto is not None:
            return crypto
        try:
            import yfinance as yf
            tk = yf.Ticker(ticker)
            info = tk.fast_info
            price, cur = info.get("last_price"), info.get("currency") or "USD"
            if price is None or not math.isfinite(float(price)) or float(price) <= 0:
                hist = tk.history(period="5d", interval="1d", auto_adjust=True)
                if hist is not None and not hist.empty:
                    price = float(hist["Close"].iloc[-1])
        except Exception as exc:
            raise ApiError(503, "market_unavailable", f"Could not fetch a price for {ticker}.") from exc
        if price is None or not math.isfinite(float(price)) or float(price) <= 0:
            raise ApiError(404, "unknown_symbol", f"No valid price for {ticker}.")
        return float(price), str(cur)

    def quote(self, symbol: str) -> Quote:
        def load():
            price, cur = self._last_price(symbol)
            return Quote(symbol, Decimal(repr(price)), cur, time.time())
        return self._cached(f"q:{symbol}", load)

    def usd_rate(self, currency: str) -> Decimal:
        if currency == "USD":
            return Decimal(1)
        factor = Decimal(1)
        if currency in ("GBp", "GBX"):      # London quotes in pence
            currency, factor = "GBP", Decimal("0.01")

        def load():
            per_usd, _ = self._last_price(f"{currency}=X")   # units of currency per 1 USD
            return Decimal(1) / Decimal(repr(per_usd))
        return self._cached(f"fx:{currency}", load) * factor
