"""Free multi-market data engine for Indian (NSE/BSE), US (NYSE/NASDAQ), and Crypto markets.

Preserves backward-compatible public signatures:
- fetch_daily_history(symbol, years)
- fetch_history(symbol, timeframe, ...)
- fetch_quote(symbol, raw_df)
- search_assets(query)
- load_company_profile(symbol)
- to_tradingview_symbol(symbol)
- is_crypto_symbol(symbol)
"""
from __future__ import annotations

import os
import sys
import time
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import requests
import yfinance as yf

if "streamlit" in sys.modules:
    try:
        import streamlit as st
        _HAS_ST = bool(hasattr(st, "runtime") and st.runtime.exists())
    except Exception:
        _HAS_ST = False
else:
    _HAS_ST = False

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

APP_DIR = os.path.dirname(os.path.abspath(__file__))
BINANCE_BASE_URL = os.getenv("BINANCE_BASE_URL", "https://api.binance.com").rstrip("/")

DATA_SOURCE_LABELS = {
    "stocks": "Yahoo Finance (yfinance) — free delayed/EOD data; intraday history capped (1m: 7d, 5m-30m: 60d, 1h: 730d).",
    "crypto": "Binance Public REST API (live 24/7 quotes & OHLCV; Yahoo Finance fallback if region-restricted).",
}

TIMEFRAME_CONFIG: Dict[str, Dict] = {
    "1m":  {"label": "1 Minute",   "yf_interval": "1m",  "yf_period": "7d",   "binance": "1m",  "limit": 500,  "intraday": True},
    "5m":  {"label": "5 Minutes",  "yf_interval": "5m",  "yf_period": "60d",  "binance": "5m",  "limit": 500,  "intraday": True},
    "15m": {"label": "15 Minutes", "yf_interval": "15m", "yf_period": "60d",  "binance": "15m", "limit": 500,  "intraday": True},
    "30m": {"label": "30 Minutes", "yf_interval": "30m", "yf_period": "60d",  "binance": "30m", "limit": 500,  "intraday": True},
    "1h":  {"label": "1 Hour",     "yf_interval": "1h",  "yf_period": "730d", "binance": "1h",  "limit": 720,  "intraday": True},
    "4h":  {"label": "4 Hours",    "yf_interval": "1h",  "yf_period": "730d", "binance": "4h",  "limit": 720,  "intraday": True, "resample": "4h"},
    "1d":  {"label": "1 Day",      "yf_interval": "1d",  "yf_period": "5y",   "binance": "1d",  "limit": 1000, "intraday": False},
    "1wk": {"label": "1 Week",     "yf_interval": "1wk", "yf_period": "10y",  "binance": "1w",  "limit": 500,  "intraday": False},
    "1mo": {"label": "1 Month",    "yf_interval": "1mo", "yf_period": "max",  "binance": "1M",  "limit": 240,  "intraday": False},
}

_SESSION = requests.Session()
_SESSION.headers.update({"User-Agent": "AIStockPredictorPro/2.0", "Accept": "application/json"})

CURATED_US_STOCKS = [
    ("AAPL", "Apple Inc.", "NASDAQ"),
    ("MSFT", "Microsoft Corporation", "NASDAQ"),
    ("NVDA", "NVIDIA Corporation", "NASDAQ"),
    ("GOOGL", "Alphabet Inc.", "NASDAQ"),
    ("AMZN", "Amazon.com Inc.", "NASDAQ"),
    ("META", "Meta Platforms Inc.", "NASDAQ"),
    ("TSLA", "Tesla Inc.", "NASDAQ"),
    ("AMD", "Advanced Micro Devices", "NASDAQ"),
    ("NFLX", "Netflix Inc.", "NASDAQ"),
    ("INTC", "Intel Corporation", "NASDAQ"),
    ("JPM", "JPMorgan Chase & Co.", "NYSE"),
    ("V", "Visa Inc.", "NYSE"),
    ("MA", "Mastercard Inc.", "NYSE"),
    ("DIS", "Walt Disney Co.", "NYSE"),
    ("KO", "Coca-Cola Co.", "NYSE"),
    ("WMT", "Walmart Inc.", "NYSE"),
    ("SPY", "SPDR S&P 500 ETF", "NYSE"),
    ("QQQ", "Invesco QQQ Trust", "NASDAQ"),
]

CURATED_CRYPTO = [
    ("BTC-USD", "Bitcoin", "Crypto"),
    ("ETH-USD", "Ethereum", "Crypto"),
    ("SOL-USD", "Solana", "Crypto"),
    ("BNB-USD", "BNB", "Crypto"),
    ("XRP-USD", "XRP", "Crypto"),
    ("ADA-USD", "Cardano", "Crypto"),
    ("DOGE-USD", "Dogecoin", "Crypto"),
    ("AVAX-USD", "Avalanche", "Crypto"),
    ("DOT-USD", "Polkadot", "Crypto"),
    ("LINK-USD", "Chainlink", "Crypto"),
    ("MATIC-USD", "Polygon", "Crypto"),
    ("LTC-USD", "Litecoin", "Crypto"),
]

CURATED_INDICES = [
    ("^NSEI", "NIFTY 50", "NSE Index"),
    ("^BSESN", "SENSEX", "BSE Index"),
    ("^NSEBANK", "NIFTY BANK", "NSE Index"),
    ("^GSPC", "S&P 500", "US Index"),
    ("^IXIC", "NASDAQ Composite", "US Index"),
    ("^DJI", "Dow Jones Industrial Average", "US Index"),
]


def _cache(ttl: int = 10):
    if _HAS_ST:
        return st.cache_data(ttl=ttl, show_spinner=False)
    return lambda fn: fn


def is_crypto_symbol(symbol: str) -> bool:
    s = str(symbol or "").upper().strip()
    return s.endswith("-USD") or s.endswith("-USDT") or s.endswith("/USDT") or s.endswith("/USD")


def _binance_pair(symbol: str) -> str:
    s = str(symbol).upper().strip().replace("/", "-")
    for suffix in ("-USDT", "-USD"):
        if s.endswith(suffix):
            return s[:-len(suffix)] + "USDT"
    return f"{s}USDT"


def _resample_ohlcv(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    if df.empty:
        return df
    agg = {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}
    out = df.resample(rule).agg(agg).dropna(subset=["Open", "High", "Low", "Close"])
    return out


@_cache(ttl=10)
def _fetch_binance_klines(symbol: str, interval: str, limit: int = 500) -> pd.DataFrame:
    pair = _binance_pair(symbol)
    url = f"{BINANCE_BASE_URL}/api/v3/klines"
    resp = _SESSION.get(url, params={"symbol": pair, "interval": interval, "limit": min(int(limit), 1000)}, timeout=12)
    resp.raise_for_status()
    batch = resp.json()
    if not isinstance(batch, list) or not batch:
        return pd.DataFrame()
    cols = ["OpenTime", "Open", "High", "Low", "Close", "Volume", "CloseTime",
            "QuoteVolume", "Trades", "TakerBuyBase", "TakerBuyQuote", "Ignore"]
    df = pd.DataFrame(batch, columns=cols)
    df["Date"] = pd.to_datetime(df["OpenTime"], unit="ms", utc=True).dt.tz_localize(None)
    for c in ["Open", "High", "Low", "Close", "Volume"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.set_index("Date")[["Open", "High", "Low", "Close", "Volume"]].dropna()
    return df.sort_index()


@_cache(ttl=10)
def _fetch_yahoo_chart_api(symbol: str, interval: str, period: str) -> pd.DataFrame:
    """Direct Yahoo Finance v8 chart API fallback when yfinance fails or is rate-limited."""
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    resp = requests.get(url, params={"range": period, "interval": interval}, headers=headers, timeout=15)
    resp.raise_for_status()
    data = resp.json()
    result = (data.get("chart", {}).get("result") or [None])[0]
    if not result:
        return pd.DataFrame()
    timestamps = result.get("timestamp") or []
    quote = (result.get("indicators", {}).get("quote") or [{}])[0]
    if not timestamps or not quote:
        return pd.DataFrame()
    df = pd.DataFrame({
        "Date": pd.to_datetime(timestamps, unit="s", utc=True).tz_localize(None),
        "Open": quote.get("open"),
        "High": quote.get("high"),
        "Low": quote.get("low"),
        "Close": quote.get("close"),
        "Volume": quote.get("volume"),
    }).set_index("Date")
    df["Volume"] = pd.to_numeric(df["Volume"], errors="coerce").fillna(0.0)
    for c in ["Open", "High", "Low", "Close"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    return df.dropna(subset=["Open", "High", "Low", "Close"]).sort_index()


@_cache(ttl=10)
def _fetch_yahoo_ohlcv(symbol: str, interval: str, period: str) -> pd.DataFrame:
    try:
        df = yf.download(symbol, period=period, interval=interval, auto_adjust=True, progress=False, threads=False, timeout=20)
        if df is not None and not df.empty:
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)
            df = df.loc[:, ~df.columns.duplicated()]
            needed = [c for c in ["Open", "High", "Low", "Close", "Volume"] if c in df.columns]
            if len(needed) >= 4:
                out = df[needed].copy()
                if "Volume" not in out.columns:
                    out["Volume"] = 0.0
                out.index = pd.to_datetime(out.index)
                if out.index.tz is not None:
                    out.index = out.index.tz_localize(None)
                out.index.name = "Date"
                cleaned = out.dropna(subset=["Open", "High", "Low", "Close"]).sort_index()
                if not cleaned.empty:
                    return cleaned
    except Exception:
        pass
    try:
        return _fetch_yahoo_chart_api(symbol, interval, period)
    except Exception:
        return pd.DataFrame()


def fetch_history(symbol: str, timeframe: str = "1d", period: Optional[str] = None) -> Tuple[pd.DataFrame, str]:
    """Fetch OHLCV history for any supported timeframe. Returns (df, source_note)."""
    tf = timeframe if timeframe in TIMEFRAME_CONFIG else "1d"
    cfg = TIMEFRAME_CONFIG[tf]
    sym = str(symbol).strip().upper()

    if is_crypto_symbol(sym):
        try:
            df = _fetch_binance_klines(sym, cfg["binance"], cfg["limit"])
            if not df.empty:
                return df, f"Binance Public API ({cfg['label']} | Live 24/7)"
        except Exception:
            pass
        # Fallback to Yahoo Finance
        yf_sym = sym.replace("-USDT", "-USD").replace("/", "-")
        df = _fetch_yahoo_ohlcv(yf_sym, cfg["yf_interval"], period or cfg["yf_period"])
        if cfg.get("resample") and not df.empty:
            df = _resample_ohlcv(df, cfg["resample"])
        return df, f"Yahoo Finance Crypto Fallback ({cfg['label']} | Delayed)"

    df = _fetch_yahoo_ohlcv(sym, cfg["yf_interval"], period or cfg["yf_period"])
    if cfg.get("resample") and not df.empty:
        df = _resample_ohlcv(df, cfg["resample"])
    note = f"Yahoo Finance ({cfg['label']} | Delayed/EOD; {cfg['yf_period']} max window)"
    return df, note


def fetch_daily_history(symbol: str, years: int = 3) -> pd.DataFrame:
    """Backward-compatible daily OHLCV fetcher."""
    period = f"{max(1, min(int(years), 10))}y"
    df, _ = fetch_history(symbol, timeframe="1d", period=period)
    return df


def fetch_quote(symbol: str, raw_df: Optional[pd.DataFrame] = None) -> Dict:
    """Return latest price, daily change %, volume, and market cap where available."""
    sym = str(symbol).strip().upper()
    price = np.nan
    prev_close = np.nan
    volume = np.nan
    market_cap = None
    currency = "INR" if sym.endswith(".NS") or sym.endswith(".BO") or sym in ("^NSEI", "^BSESN", "^NSEBANK") else "USD"

    if raw_df is not None and not raw_df.empty:
        price = float(raw_df["Close"].iloc[-1])
        prev_close = float(raw_df["Close"].iloc[-2]) if len(raw_df) >= 2 else price
        volume = float(raw_df["Volume"].iloc[-1]) if "Volume" in raw_df.columns else 0.0

    if is_crypto_symbol(sym):
        try:
            pair = _binance_pair(sym)
            r = _SESSION.get(f"{BINANCE_BASE_URL}/api/v3/ticker/24hr", params={"symbol": pair}, timeout=8)
            if r.ok:
                d = r.json()
                price = float(d.get("lastPrice", price))
                pct = float(d.get("priceChangePercent", 0.0))
                volume = float(d.get("volume", volume))
                return {
                    "symbol": sym, "price": price, "change_pct": pct,
                    "volume": volume, "market_cap": None, "currency": "USD",
                    "source": "Binance 24h Ticker",
                }
        except Exception:
            pass

    try:
        tk = yf.Ticker(sym)
        fi = tk.fast_info
        if fi:
            price = float(fi.get("lastPrice") or price)
            prev_close = float(fi.get("previousClose") or prev_close)
            market_cap = fi.get("marketCap")
            currency = fi.get("currency") or currency
    except Exception:
        pass

    pct = ((price - prev_close) / prev_close * 100.0) if (np.isfinite(price) and np.isfinite(prev_close) and prev_close != 0) else 0.0
    return {
        "symbol": sym,
        "price": price,
        "change_pct": pct,
        "volume": volume,
        "market_cap": market_cap,
        "currency": currency,
        "source": "Yahoo Finance (Delayed)" if not is_crypto_symbol(sym) else "Yahoo Finance Crypto",
    }


@_cache(ttl=3600)
def _load_nse_catalog() -> pd.DataFrame:
    for fname in ("listed_stocks_cache.csv", "nse_master_equities.csv"):
        p = os.path.join(APP_DIR, fname)
        if os.path.exists(p):
            try:
                df = pd.read_csv(p, dtype=str).fillna("")
                if "yahoo" in df.columns and "name" in df.columns:
                    df["market"] = "NSE"
                    return df[["yahoo", "name", "market"]].rename(columns={"yahoo": "symbol"})
                if "SYMBOL" in df.columns and "NAME OF COMPANY" in df.columns:
                    out = pd.DataFrame({
                        "symbol": df["SYMBOL"].str.strip() + ".NS",
                        "name": df["NAME OF COMPANY"].str.strip(),
                        "market": "NSE",
                    })
                    return out
            except Exception:
                pass
    return pd.DataFrame(columns=["symbol", "name", "market"])


@_cache(ttl=300)
def _search_yahoo_live(query: str, limit: int = 15) -> List[Dict]:
    """Live symbol search via Yahoo Finance so any global/NSE/BSE/crypto ticker can be found."""
    try:
        url = "https://query2.finance.yahoo.com/v1/finance/search"
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
        resp = requests.get(url, params={"q": query, "quotesCount": limit, "newsCount": 0}, headers=headers, timeout=8)
        resp.raise_for_status()
        quotes = resp.json().get("quotes") or []
        out: List[Dict] = []
        for item in quotes:
            sym = item.get("symbol")
            if not sym:
                continue
            out.append({
                "symbol": sym,
                "name": item.get("shortname") or item.get("longname") or sym,
                "market": item.get("exchDisp") or item.get("exchange") or "Global",
            })
        return out
    except Exception:
        return []


def search_assets(query: str = "", market_filter: str = "All", limit: int = 25) -> List[Dict]:
    """Search NSE, BSE, US, and Crypto assets (local catalog + live Yahoo Finance search)."""
    q = str(query or "").strip().lower()
    rows: List[Dict] = []

    if market_filter in ("All", "US", "Stocks"):
        for s, n, ex in CURATED_US_STOCKS:
            rows.append({"symbol": s, "name": n, "market": ex})
    if market_filter in ("All", "Crypto"):
        for s, n, ex in CURATED_CRYPTO:
            rows.append({"symbol": s, "name": n, "market": ex})
    if market_filter in ("All", "Indices"):
        for s, n, ex in CURATED_INDICES:
            rows.append({"symbol": s, "name": n, "market": ex})
    if market_filter in ("All", "India", "NSE", "Stocks"):
        nse_df = _load_nse_catalog()
        if not nse_df.empty:
            if q:
                mask = nse_df["symbol"].str.lower().str.contains(q, na=False) | nse_df["name"].str.lower().str.contains(q, na=False)
                sub = nse_df[mask].head(limit)
            else:
                sub = nse_df.head(15)
            rows.extend(sub.to_dict("records"))

    if q:
        filtered = [r for r in rows if q in r["symbol"].lower() or q in r["name"].lower()]
        seen = {r["symbol"] for r in filtered}
        for live in _search_yahoo_live(q, limit=10):
            if live["symbol"] not in seen:
                filtered.append(live)
                seen.add(live["symbol"])
        if not any(r["symbol"].lower() == q for r in filtered):
            filtered.append({"symbol": q.upper(), "name": f"Custom Ticker ({q.upper()})", "market": "Custom"})
        return filtered[:limit]
    return rows[:limit]


@_cache(ttl=3600)
def load_company_profile(symbol: str) -> Dict:
    sym = str(symbol).strip().upper()
    if is_crypto_symbol(sym):
        return {"name": sym, "sector": "Cryptocurrency", "industry": "Digital Assets", "summary": "24/7 decentralized digital asset."}
    try:
        info = yf.Ticker(sym).info or {}
        return {
            "name": info.get("longName") or info.get("shortName") or sym,
            "sector": info.get("sector", "N/A"),
            "industry": info.get("industry", "N/A"),
            "summary": info.get("longBusinessSummary", ""),
        }
    except Exception:
        return {"name": sym, "sector": "N/A", "industry": "N/A", "summary": ""}


def to_tradingview_symbol(symbol: str) -> str:
    s = str(symbol).strip().upper()
    if s.endswith(".NS"):
        return f"NSE:{s[:-3]}"
    if s.endswith(".BO"):
        return f"BSE:{s[:-3]}"
    if is_crypto_symbol(s):
        base = s.replace("-USDT", "").replace("-USD", "").replace("/USDT", "").replace("/USD", "")
        return f"BINANCE:{base}USDT"
    return s
