"""Technical analysis indicators, Heikin-Ashi, and signal explanations."""
from __future__ import annotations

from typing import Dict, List, Tuple

import numpy as np
import pandas as pd


def compute_heikin_ashi(df: pd.DataFrame) -> pd.DataFrame:
    """Compute Heikin-Ashi OHLCV from standard OHLCV."""
    ha = df.copy()
    ha["HA_Close"] = (df["Open"] + df["High"] + df["Low"] + df["Close"]) / 4.0
    ha_open = np.zeros(len(df))
    ha_open[0] = (df["Open"].iloc[0] + df["Close"].iloc[0]) / 2.0
    for i in range(1, len(df)):
        ha_open[i] = (ha_open[i - 1] + ha["HA_Close"].iloc[i - 1]) / 2.0
    ha["HA_Open"] = ha_open
    ha["HA_High"] = np.maximum(df["High"].values, np.maximum(ha["HA_Open"].values, ha["HA_Close"].values))
    ha["HA_Low"] = np.minimum(df["Low"].values, np.minimum(ha["HA_Open"].values, ha["HA_Close"].values))
    return ha


def add_all_indicators(df: pd.DataFrame, is_intraday: bool = False) -> pd.DataFrame:
    """Add EMA(9,20,50,200), SMA(20,50,200), RSI(14), MACD, Bollinger Bands, ATR, VWAP, Volatility."""
    out = df.copy()
    close = out["Close"]
    high = out["High"]
    low = out["Low"]
    vol = out["Volume"] if "Volume" in out.columns else pd.Series(0.0, index=out.index)

    # EMAs & SMAs
    for p in (9, 20, 50, 200):
        out[f"EMA_{p}"] = close.ewm(span=p, adjust=False).mean()
    for p in (20, 50, 200):
        out[f"SMA_{p}"] = close.rolling(window=p, min_periods=1).mean()

    # RSI (14)
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    out["RSI"] = 100.0 - (100.0 / (1.0 + rs))

    # MACD (12, 26, 9)
    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    out["MACD"] = ema12 - ema26
    out["MACD_Signal"] = out["MACD"].ewm(span=9, adjust=False).mean()
    out["MACD_Hist"] = out["MACD"] - out["MACD_Signal"]

    # Bollinger Bands (20, 2)
    bb_mid = close.rolling(20, min_periods=1).mean()
    bb_std = close.rolling(20, min_periods=1).std().fillna(0)
    out["BB_Mid"] = bb_mid
    out["BB_Upper"] = bb_mid + 2.0 * bb_std
    out["BB_Lower"] = bb_mid - 2.0 * bb_std

    # ATR (14)
    tr = pd.concat([
        high - low,
        (high - close.shift(1)).abs(),
        (low - close.shift(1)).abs(),
    ], axis=1).max(axis=1)
    out["ATR"] = tr.rolling(14, min_periods=1).mean()

    # Annualized / rolling volatility
    out["Volatility_20"] = close.pct_change().rolling(20, min_periods=2).std() * np.sqrt(252) * 100.0

    # VWAP (meaningful for intraday)
    if is_intraday and vol.sum() > 0:
        tp = (high + low + close) / 3.0
        out["VWAP"] = (tp * vol).cumsum() / vol.replace(0, np.nan).cumsum()
    else:
        out["VWAP"] = np.nan

    return out


def analyze_signals(df: pd.DataFrame) -> Dict:
    """Generate structured technical summary + human-readable signal explanations."""
    if df.empty:
        return {"trend": "Neutral", "score": 0, "signals": []}

    last = df.iloc[-1]
    prev = df.iloc[-2] if len(df) >= 2 else last
    price = float(last["Close"])
    signals: List[Dict[str, str]] = []
    score = 0

    # 1. Trend via EMA 50 & EMA 200
    ema50 = float(last.get("EMA_50", price))
    ema200 = float(last.get("EMA_200", price))
    if price > ema50 > ema200:
        trend = "Strong Bullish"
        score += 2
        signals.append({"indicator": "EMA Trend", "bias": "Bullish", "reason": "Price is above EMA 50 and EMA 50 is above EMA 200 (uptrend alignment)."})
    elif price < ema50 < ema200:
        trend = "Strong Bearish"
        score -= 2
        signals.append({"indicator": "EMA Trend", "bias": "Bearish", "reason": "Price is below EMA 50 and EMA 50 is below EMA 200 (downtrend alignment)."})
    elif price > ema50:
        trend = "Bullish"
        score += 1
        signals.append({"indicator": "EMA 50", "bias": "Bullish", "reason": "Price is trading above the 50-period EMA."})
    else:
        trend = "Bearish"
        score -= 1
        signals.append({"indicator": "EMA 50", "bias": "Bearish", "reason": "Price is trading below the 50-period EMA."})

    # 2. EMA 9 / 20 Crossover
    ema9, ema20 = float(last.get("EMA_9", price)), float(last.get("EMA_20", price))
    p_ema9, p_ema20 = float(prev.get("EMA_9", price)), float(prev.get("EMA_20", price))
    if p_ema9 <= p_ema20 and ema9 > ema20:
        score += 2
        signals.append({"indicator": "EMA 9/20 Cross", "bias": "Bullish", "reason": "EMA 9 just crossed above EMA 20 — short-term bullish momentum."})
    elif p_ema9 >= p_ema20 and ema9 < ema20:
        score -= 2
        signals.append({"indicator": "EMA 9/20 Cross", "bias": "Bearish", "reason": "EMA 9 just crossed below EMA 20 — short-term bearish momentum."})

    # 3. RSI
    rsi = float(last.get("RSI", 50.0))
    if rsi >= 70:
        score -= 1
        signals.append({"indicator": f"RSI ({rsi:.1f})", "bias": "Bearish", "reason": "RSI >= 70 indicates overbought conditions; pullback risk is elevated."})
    elif rsi <= 30:
        score += 1
        signals.append({"indicator": f"RSI ({rsi:.1f})", "bias": "Bullish", "reason": "RSI <= 30 indicates oversold conditions; bounce potential."})
    else:
        signals.append({"indicator": f"RSI ({rsi:.1f})", "bias": "Neutral", "reason": "RSI is in neutral territory (30–70)."})

    # 4. MACD
    macd, sig = float(last.get("MACD", 0.0)), float(last.get("MACD_Signal", 0.0))
    if macd > sig:
        score += 1
        signals.append({"indicator": "MACD", "bias": "Bullish", "reason": "MACD line is above Signal line, indicating positive momentum."})
    else:
        score -= 1
        signals.append({"indicator": "MACD", "bias": "Bearish", "reason": "MACD line is below Signal line, indicating negative momentum."})

    # 5. Bollinger Bands
    bb_u, bb_l = float(last.get("BB_Upper", price)), float(last.get("BB_Lower", price))
    if price >= bb_u:
        signals.append({"indicator": "Bollinger Bands", "bias": "Bearish", "reason": "Price is touching/above the upper Bollinger Band (stretched)." })
    elif price <= bb_l:
        signals.append({"indicator": "Bollinger Bands", "bias": "Bullish", "reason": "Price is touching/below the lower Bollinger Band (potential mean reversion)." })

    # Support & Resistance (recent 20-bar)
    recent = df.tail(30)
    support = float(recent["Low"].min())
    resistance = float(recent["High"].max())

    return {
        "trend": trend,
        "score": score,
        "signals": signals,
        "support": support,
        "resistance": resistance,
        "rsi": rsi,
        "macd": macd,
        "atr": float(last.get("ATR", 0.0)),
        "volatility": float(last.get("Volatility_20", 0.0)) if pd.notna(last.get("Volatility_20")) else 0.0,
    }
