"""Market data, AI prediction, Technical, SMC, Scanner, and Backtest router for the Futuristic Command Center."""
from __future__ import annotations

import logging
import math
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
from fastapi import APIRouter, HTTPException, Query, Request
from sklearn.ensemble import ExtraTreesRegressor, GradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import Ridge
from sklearn.neural_network import MLPRegressor
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

ROOT_DIR = str(Path(__file__).resolve().parent.parent)
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import backtester
import indicators
import market_data
import smc_analysis

log = logging.getLogger("papertrading.hub")

router = APIRouter(prefix="/api", tags=["Market & AI Hub"])

TTL = {
    "1m": 30,
    "5m": 45,
    "15m": 60,
    "30m": 90,
    "1h": 120,
    "4h": 180,
    "1d": 300,
    "1wk": 900,
    "1mo": 900,
}

_df_cache: Dict[Tuple[str, str], Tuple[float, pd.DataFrame, str]] = {}
_cache_lock = threading.Lock()

MODELS = {
    "Ridge": lambda: make_pipeline(StandardScaler(), Ridge(alpha=1.0)),
    "Random Forest": lambda: RandomForestRegressor(n_estimators=150, min_samples_leaf=5, n_jobs=1, random_state=42),
    "Extra Trees": lambda: ExtraTreesRegressor(n_estimators=150, min_samples_leaf=5, n_jobs=1, random_state=42),
    "Gradient Boosting": lambda: GradientBoostingRegressor(
        n_estimators=150, max_depth=3, learning_rate=0.05, subsample=0.8, random_state=42
    ),
    "Neural Network": lambda: make_pipeline(
        StandardScaler(), MLPRegressor(hidden_layer_sizes=(64, 32), max_iter=400, early_stopping=True, random_state=42)
    ),
}

SCANNER_UNIVERSE = {
    "US": ["AAPL", "MSFT", "NVDA", "GOOGL", "AMZN", "META", "TSLA", "AMD"],
    "India": [
        "RELIANCE.NS",
        "TCS.NS",
        "INFY.NS",
        "HDFCBANK.NS",
        "ICICIBANK.NS",
        "SBIN.NS",
        "TATAMOTORS.NS",
        "ITC.NS",
    ],
    "Crypto": ["BTC-USD", "ETH-USD", "SOL-USD", "BNB-USD", "XRP-USD", "ADA-USD", "DOGE-USD", "AVAX-USD"],
}


def _finite(val: Any, default: Optional[float] = None) -> Optional[float]:
    try:
        f = float(val)
        return f if math.isfinite(f) else default
    except Exception:
        return default


def _format_times(index: pd.DatetimeIndex, is_intraday: bool) -> List[Any]:
    idx = index.tz_localize(None) if getattr(index, "tz", None) is not None else index
    if is_intraday:
        return (idx.astype("int64") // 10**9).tolist()
    return [d.strftime("%Y-%m-%d") for d in idx]


def _get_df(symbol: str, interval: str) -> Tuple[pd.DataFrame, str, float, bool]:
    tf = interval if interval in market_data.TIMEFRAME_CONFIG else None
    if tf is None:
        raise HTTPException(400, f"Unsupported interval '{interval}'. Use one of {list(market_data.TIMEFRAME_CONFIG)}")

    sym = symbol.strip().upper()
    key = (sym, tf)
    ttl = TTL.get(tf, 180)
    with _cache_lock:
        hit = _df_cache.get(key)
        if hit and (time.time() - hit[0]) < ttl:
            return hit[1], hit[2], hit[0], False

    last_err = "provider returned no rows"
    for attempt in range(2):
        try:
            df, src = market_data.fetch_history(sym, timeframe=tf)
            if df is not None and not df.empty:
                df = df.dropna(subset=["Open", "High", "Low", "Close"]).sort_index()
                df = df[~df.index.duplicated(keep="last")]
                if not df.empty:
                    ts = time.time()
                    with _cache_lock:
                        _df_cache[key] = (ts, df, src)
                    return df, src, ts, False
        except Exception as exc:
            last_err = str(exc)
        if attempt == 0:
            time.sleep(0.5)

    if hit:
        age = time.time() - hit[0]
        return hit[1], hit[2], hit[0], age > ttl * 3

    raise HTTPException(503, f"Data unavailable for {sym}: {last_err}")


def _usd_rate_safe(request: Request, currency: str) -> Optional[float]:
    cur = str(currency or "USD").upper()
    if cur == "USD":
        return 1.0
    try:
        rate = request.app.state.market.usd_rate(currency)
        return _finite(rate)
    except Exception:
        return None


def _quote_payload(request: Request, sym: str, df: pd.DataFrame) -> dict:
    q = market_data.fetch_quote(sym, df)
    cur = str(q.get("currency") or "USD")
    native_p = _finite(q.get("price"))
    fx = _usd_rate_safe(request, cur)
    usd_p = (native_p * fx) if (native_p is not None and fx is not None) else None
    return {
        "symbol": sym,
        "price": native_p,
        "price_usd": usd_p,
        "currency": cur,
        "fx_rate": fx,
        "change_pct": _finite(q.get("change_pct"), 0.0),
        "volume": _finite(q.get("volume"), 0.0),
        "market_cap": _finite(q.get("market_cap")),
        "source": q.get("source", ""),
    }


def _build_features(df: pd.DataFrame) -> pd.DataFrame:
    c = df["Close"]
    f = pd.DataFrame(index=df.index)
    for lag in (1, 2, 3, 5, 10, 20):
        f[f"ret{lag}"] = c.pct_change(lag)
    f["sma10"] = c / c.rolling(10).mean()
    f["sma50"] = c / c.rolling(50).mean()
    f["vol10"] = c.pct_change().rolling(10).std()
    f["range"] = (df["High"] - df["Low"]) / c.replace(0, np.nan)
    vol = df["Volume"] if "Volume" in df.columns else pd.Series(0.0, index=df.index)
    f["volchg"] = vol.pct_change().replace([np.inf, -np.inf], np.nan).fillna(0.0)
    d = c.diff()
    g = d.clip(lower=0).rolling(14).mean()
    l = (-d.clip(upper=0)).rolling(14).mean()
    f["rsi"] = 100.0 - 100.0 / (1.0 + g / l.replace(0, np.nan))
    return f.replace([np.inf, -np.inf], np.nan)


def _model_row(name: str, te: pd.DataFrame, p: np.ndarray, r: float, last: float, fx: Optional[float]) -> dict:
    err = te["target"].values - p
    pred_native = last * (1.0 + r)
    return {
        "name": name,
        "predicted_price": pred_native,
        "predicted_price_usd": pred_native * fx if fx is not None else None,
        "change_pct": r * 100.0,
        "mae_pct": float(np.mean(np.abs(err)) * 100.0),
        "rmse_pct": float(np.sqrt(np.mean(err**2)) * 100.0),
        "direction_accuracy": float(np.mean(np.sign(p) == np.sign(te["target"].values)) * 100.0),
    }


def _series_points(times: List[Any], series: pd.Series) -> List[dict]:
    out = []
    for t, val in zip(times, series.tolist()):
        fv = _finite(val)
        if fv is not None:
            out.append({"time": t, "value": fv})
    return out


@router.get("/search")
def search(
    q: str = Query("", max_length=60),
    market: str = Query("All", max_length=20),
    limit: int = Query(20, ge=1, le=50),
):
    return {"items": market_data.search_assets(q, market_filter=market, limit=limit)}


@router.get("/profile")
def profile(symbol: str):
    return market_data.load_company_profile(symbol.strip().upper())


@router.get("/ticker")
def ticker(request: Request):
    items = [
        ("^NSEI", "NIFTY 50"),
        ("^BSESN", "SENSEX"),
        ("^GSPC", "S&P 500"),
        ("^IXIC", "NASDAQ"),
        ("BTC-USD", "BITCOIN"),
        ("ETH-USD", "ETHEREUM"),
        ("USDINR=X", "USD/INR"),
    ]

    def _one(pair: Tuple[str, str]) -> dict:
        sym, label = pair
        try:
            df, _, _, _ = _get_df(sym, "1d")
            q = _quote_payload(request, sym, df)
            return {
                "symbol": sym,
                "label": label,
                "price": q["price"],
                "price_usd": q["price_usd"],
                "currency": q["currency"],
                "change_pct": q["change_pct"],
                "ok": q["price"] is not None,
            }
        except Exception:
            return {"symbol": sym, "label": label, "ok": False}

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(_one, items))
    return {"items": results}


@router.get("/history")
def history(request: Request, symbol: str, interval: str = "1d"):
    sym = symbol.strip().upper()
    df_raw, src, fetched, stale = _get_df(sym, interval)
    is_intra = market_data.TIMEFRAME_CONFIG[interval]["intraday"]
    df = indicators.add_all_indicators(df_raw, is_intraday=is_intra)
    sig = indicators.analyze_signals(df)
    q = _quote_payload(request, sym, df_raw)

    times = _format_times(df.index, is_intra)
    # Deduplicate formatted times while keeping the last bar per timestamp (daily dates or epoch seconds)
    seen = set()
    keep_idx = []
    for i in range(len(times) - 1, -1, -1):
        if times[i] not in seen:
            seen.add(times[i])
            keep_idx.append(i)
    keep_idx.reverse()

    df_t = df.iloc[keep_idx]
    t_clean = [times[i] for i in keep_idx]
    vols = df_t["Volume"] if "Volume" in df_t.columns else pd.Series(0.0, index=df_t.index)

    candles = [
        {
            "time": t,
            "open": float(o),
            "high": float(h),
            "low": float(l),
            "close": float(c),
            "volume": float(_finite(v, 0.0) or 0.0),
        }
        for t, o, h, l, c, v in zip(t_clean, df_t["Open"], df_t["High"], df_t["Low"], df_t["Close"], vols)
    ]

    return {
        "symbol": sym,
        "interval": interval,
        "source": src,
        "fetched_at": fetched,
        "stale": stale,
        "rows": len(candles),
        "quote": q,
        "support": _finite(sig.get("support")),
        "resistance": _finite(sig.get("resistance")),
        "candles": candles,
        "overlays": {
            "ema20": _series_points(t_clean, df_t["EMA_20"]),
            "ema50": _series_points(t_clean, df_t["EMA_50"]),
            "bb_upper": _series_points(t_clean, df_t["BB_Upper"]),
            "bb_lower": _series_points(t_clean, df_t["BB_Lower"]),
            "vwap": _series_points(t_clean, df_t["VWAP"]) if is_intra else [],
        },
    }


@router.get("/signals")
def signals(request: Request, symbol: str, interval: str = "1d"):
    sym = symbol.strip().upper()
    df_raw, src, _, _ = _get_df(sym, interval)
    is_intra = market_data.TIMEFRAME_CONFIG[interval]["intraday"]
    df = indicators.add_all_indicators(df_raw, is_intraday=is_intra)
    sig = indicators.analyze_signals(df)
    q = _quote_payload(request, sym, df_raw)
    last = df.iloc[-1]
    return {
        "symbol": sym,
        "interval": interval,
        "source": src,
        "quote": q,
        "trend": sig.get("trend", "Neutral"),
        "score": int(sig.get("score", 0)),
        "rsi": _finite(sig.get("rsi"), 50.0),
        "atr": _finite(sig.get("atr"), 0.0),
        "volatility": _finite(sig.get("volatility"), 0.0),
        "support": _finite(sig.get("support")),
        "resistance": _finite(sig.get("resistance")),
        "indicators": {
            "ema_9": _finite(last.get("EMA_9")),
            "ema_20": _finite(last.get("EMA_20")),
            "ema_50": _finite(last.get("EMA_50")),
            "ema_200": _finite(last.get("EMA_200")),
            "macd": _finite(last.get("MACD")),
            "macd_signal": _finite(last.get("MACD_Signal")),
            "macd_hist": _finite(last.get("MACD_Hist")),
            "bb_upper": _finite(last.get("BB_Upper")),
            "bb_lower": _finite(last.get("BB_Lower")),
        },
        "signals": sig.get("signals", []),
    }


@router.get("/smc")
def smc(request: Request, symbol: str, interval: str = "1d"):
    sym = symbol.strip().upper()
    df_raw, src, _, _ = _get_df(sym, interval)
    is_intra = market_data.TIMEFRAME_CONFIG[interval]["intraday"]
    df = indicators.add_all_indicators(df_raw, is_intraday=is_intra)
    sig = indicators.analyze_signals(df)
    res = smc_analysis.run_smc_analysis(df)
    q = _quote_payload(request, sym, df_raw)
    fx = q["fx_rate"] or 1.0

    def _ser(obj: Any) -> Any:
        if isinstance(obj, pd.Timestamp):
            return obj.strftime("%Y-%m-%d %H:%M") if is_intra else obj.strftime("%Y-%m-%d")
        if isinstance(obj, dict):
            return {k: _ser(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [_ser(v) for v in obj]
        if isinstance(obj, (np.floating, float)):
            return _finite(obj)
        if isinstance(obj, (np.integer, int)):
            return int(obj)
        return obj

    price_usd = q["price_usd"] or _finite(df["Close"].iloc[-1], 0.0)
    atr_usd = (_finite(sig.get("atr"), 0.0) or 0.0) * fx
    sup_usd = (_finite(sig.get("support"), 0.0) or 0.0) * fx
    res_usd = (_finite(sig.get("resistance"), 0.0) or 0.0) * fx

    sl_usd = min(sup_usd, price_usd - 1.5 * atr_usd) if (sup_usd > 0 and atr_usd > 0) else price_usd * 0.96
    sl_usd = max(0.01, min(sl_usd, price_usd * 0.99))
    tp_usd = max(res_usd, price_usd + 2.5 * atr_usd) if atr_usd > 0 else price_usd * 1.08
    if tp_usd <= price_usd:
        tp_usd = price_usd * 1.06

    return {
        "symbol": sym,
        "interval": interval,
        "source": src,
        "quote": q,
        "disclaimer": res["disclaimer"],
        "swings": _ser(res.get("swings", {})),
        "bos_choch": _ser(res.get("bos_choch", [])),
        "fvg": _ser(res.get("fvgs", [])),
        "zones": _ser(res.get("zones", {})),
        "sweeps": _ser(res.get("sweeps", [])),
        "fibs": _ser(res.get("fibs", {})),
        "candles": _ser(res.get("candles", [])),
        "trade_plan": {
            "entry_usd": round(price_usd, 4),
            "stop_loss_usd": round(sl_usd, 4),
            "take_profit_usd": round(tp_usd, 4),
            "rr_ratio": round((tp_usd - price_usd) / max(price_usd - sl_usd, 1e-6), 2),
        },
    }


@router.get("/predict")
def predict(request: Request, symbol: str, interval: str = "1d", test_pct: int = Query(20, ge=10, le=40)):
    sym = symbol.strip().upper()
    df_raw, src, _, _ = _get_df(sym, interval)
    df = df_raw.tail(3000)
    X = _build_features(df)
    data = X.assign(target=df["Close"].shift(-1) / df["Close"] - 1.0).dropna()
    if len(data) < 120:
        raise HTTPException(422, f"Not enough history ({len(data)} valid rows; need at least 120) to train models honestly.")

    cut = max(60, int(len(data) * (1.0 - test_pct / 100.0)))
    if len(data) - cut < 15:
        raise HTTPException(422, "Test split too small; increase Test % or use a wider timeframe.")
    tr, te = data.iloc[:cut], data.iloc[cut:]
    cols = list(X.columns)
    last = float(df["Close"].iloc[-1])

    q = _quote_payload(request, sym, df_raw)
    fx = q["fx_rate"]

    out: List[dict] = []
    test_p: List[np.ndarray] = []
    next_r: List[float] = []
    latest_row = X.iloc[[-1]][cols]
    if latest_row.isna().any(axis=None):
        latest_row = latest_row.fillna(0.0)

    for name, mk in MODELS.items():
        m = mk().fit(tr[cols], tr["target"])
        p = m.predict(te[cols])
        r = float(m.predict(latest_row)[0])
        test_p.append(p)
        next_r.append(r)
        out.append(_model_row(name, te, p, r, last, fx))

    ep = np.mean(test_p, axis=0)
    er = float(np.mean(next_r))
    ens = _model_row("Ensemble (average)", te, ep, er, last, fx)
    rmse_pct = float(np.sqrt(np.mean((te["target"].values - ep) ** 2)))
    ens["range_low"] = last * (1.0 + er - rmse_pct)
    ens["range_high"] = last * (1.0 + er + rmse_pct)
    if fx is not None:
        ens["range_low_usd"] = ens["range_low"] * fx
        ens["range_high_usd"] = ens["range_high"] * fx
    out.append(ens)

    # Derive actionable trade ticket suggestion using ATR & Ensemble
    df_ind = indicators.add_all_indicators(df_raw, is_intraday=market_data.TIMEFRAME_CONFIG[interval]["intraday"])
    sig = indicators.analyze_signals(df_ind)
    atr = _finite(sig.get("atr"), last * 0.02) or last * 0.02
    up_votes = sum(1 for r in next_r if r > 0)
    n_single = len(next_r)
    bias = "LONG" if up_votes > n_single / 2 else ("SHORT" if up_votes < n_single / 2 else "NEUTRAL")
    fx_val = fx or 1.0
    entry_usd = q["price_usd"] or (last * fx_val)
    sl_usd = max(0.01, entry_usd - max(1.5 * atr * fx_val, entry_usd * 0.02))
    tp_usd = max(entry_usd * 1.02, ens.get("predicted_price_usd") or entry_usd * 1.04)
    if er <= 0:
        tp_usd = entry_usd + max(2.0 * atr * fx_val, entry_usd * 0.04)

    return {
        "symbol": sym,
        "interval": interval,
        "last_close": last,
        "last_close_usd": entry_usd,
        "currency": q["currency"],
        "fx_rate": fx,
        "horizon": "next candle",
        "always_up_accuracy": float((te["target"] > 0).mean() * 100.0),
        "test_rows": len(te),
        "models": out,
        "trade_signal": {
            "bias": bias,
            "up_votes": up_votes,
            "total_models": n_single,
            "suggested_entry_usd": round(entry_usd, 4),
            "suggested_sl_usd": round(sl_usd, 4),
            "suggested_tp_usd": round(tp_usd, 4),
        },
        "source": src,
        "note": "Educational only. Not financial advice; no prediction is guaranteed.",
    }


@router.get("/backtest")
def run_backtest_endpoint(
    symbol: str,
    interval: str = "1d",
    strategy: str = "EMA 9/20 Crossover",
    capital: float = Query(100_000.0, ge=100.0, le=100_000_000.0),
    sl: float = Query(3.0, ge=0.1, le=50.0),
    tp: float = Query(6.0, ge=0.1, le=200.0),
    comm: float = Query(0.1, ge=0.0, le=5.0),
):
    sym = symbol.strip().upper()
    df_raw, src, _, _ = _get_df(sym, interval)
    is_intra = market_data.TIMEFRAME_CONFIG[interval]["intraday"]
    df = indicators.add_all_indicators(df_raw, is_intraday=is_intra)
    bt = backtester.run_backtest(
        df,
        strategy=strategy,
        initial_capital=capital,
        stop_loss_pct=sl,
        take_profit_pct=tp,
        commission_pct=comm,
    )
    if "error" in bt:
        raise HTTPException(422, bt["error"])

    eq_series = bt["equity_curve"]
    times = _format_times(eq_series.index, is_intra)
    seen = set()
    curve = []
    for t, v in zip(times, eq_series.values):
        fv = _finite(v)
        if fv is not None and t not in seen:
            seen.add(t)
            curve.append({"time": t, "value": round(fv, 2)})

    trades_df = bt["trades"]
    trades_out = []
    if not trades_df.empty:
        for _, row in trades_df.tail(150).iloc[::-1].iterrows():
            d = row["Date"]
            d_str = d.strftime("%Y-%m-%d %H:%M") if is_intra else d.strftime("%Y-%m-%d")
            trades_out.append({
                "date": d_str,
                "action": str(row["Action"]),
                "price": round(float(row["Price"]), 4),
                "pnl": round(float(row["PnL"]), 2),
            })

    return {
        "symbol": sym,
        "interval": interval,
        "strategy": strategy,
        "source": src,
        "final_equity": round(_finite(bt["final_equity"], capital) or capital, 2),
        "total_return_pct": round(_finite(bt["total_return_pct"], 0.0) or 0.0, 2),
        "max_drawdown_pct": round(_finite(bt["max_drawdown_pct"], 0.0) or 0.0, 2),
        "win_rate_pct": round(_finite(bt["win_rate_pct"], 0.0) or 0.0, 1),
        "profit_factor": _finite(bt["profit_factor"]),
        "num_trades": int(bt["num_trades"]),
        "equity_curve": curve,
        "trades": trades_out,
    }


@router.get("/scanner")
def scanner(request: Request, market: str = Query("US", max_length=20)):
    if market == "All":
        symbols = SCANNER_UNIVERSE["US"][:4] + SCANNER_UNIVERSE["India"][:4] + SCANNER_UNIVERSE["Crypto"][:4]
    elif market in SCANNER_UNIVERSE:
        symbols = SCANNER_UNIVERSE[market]
    else:
        symbols = SCANNER_UNIVERSE["US"]

    def _scan_one(sym: str) -> dict:
        try:
            df_raw, _, _, _ = _get_df(sym, "1d")
            df = indicators.add_all_indicators(df_raw, is_intraday=False)
            sig = indicators.analyze_signals(df)
            q = _quote_payload(request, sym, df_raw)
            return {
                "symbol": sym,
                "price": q["price"],
                "price_usd": q["price_usd"],
                "currency": q["currency"],
                "change_pct": q["change_pct"],
                "rsi": round(_finite(sig.get("rsi"), 50.0) or 50.0, 1),
                "trend": sig.get("trend", "Neutral"),
                "score": int(sig.get("score", 0)),
                "support": _finite(sig.get("support")),
                "resistance": _finite(sig.get("resistance")),
                "ok": True,
            }
        except Exception:
            return {"symbol": sym, "ok": False}

    with ThreadPoolExecutor(max_workers=6) as pool:
        rows = [r for r in pool.map(_scan_one, symbols) if r.get("ok")]
    rows.sort(key=lambda r: abs(r["score"]), reverse=True)
    return {"market": market, "items": rows}
