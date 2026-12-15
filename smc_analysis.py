"""Wysetrade-inspired Smart Money & Price Action Analysis (heuristic educational detections)."""
from __future__ import annotations

from typing import Dict, List

import numpy as np
import pandas as pd


SMC_DISCLAIMER = (
    "Automated Smart Money & Price Action detections are heuristic approximations based on historical OHLCV data. "
    "They are not guaranteed to be accurate and should be used strictly for educational analysis."
)


def detect_swings(df: pd.DataFrame, window: int = 5) -> Dict[str, List[Dict]]:
    """Detect swing highs and swing lows, then label HH, HL, LH, LL."""
    if len(df) < window * 2 + 1:
        return {"highs": [], "lows": []}

    highs, lows = [], []
    h_vals = df["High"].values
    l_vals = df["Low"].values
    idx = df.index

    for i in range(window, len(df) - window):
        if h_vals[i] == np.max(h_vals[i - window: i + window + 1]):
            label = "HH" if (not highs or h_vals[i] > highs[-1]["price"]) else "LH"
            highs.append({"pos": i, "date": idx[i], "price": float(h_vals[i]), "label": label})
        if l_vals[i] == np.min(l_vals[i - window: i + window + 1]):
            label = "HL" if (not lows or l_vals[i] > lows[-1]["price"]) else "LL"
            lows.append({"pos": i, "date": idx[i], "price": float(l_vals[i]), "label": label})

    return {"highs": highs[-6:], "lows": lows[-6:]}


def detect_bos_choch(df: pd.DataFrame, swings: Dict) -> List[Dict]:
    """Detect Break of Structure (BOS) and Change of Character (CHOCH)."""
    events: List[Dict] = []
    if df.empty or not swings["highs"] or not swings["lows"]:
        return events

    last_close = float(df["Close"].iloc[-1])
    last_date = df.index[-1]
    last_high = swings["highs"][-1]
    last_low = swings["lows"][-1]

    if last_close > last_high["price"]:
        ev_type = "CHOCH (Bullish)" if last_high["label"] == "LH" else "BOS (Bullish)"
        events.append({
            "type": ev_type,
            "date": last_date,
            "level": last_high["price"],
            "explanation": f"Price closed above recent swing high ({last_high['price']:.2f}), signaling {ev_type}.",
        })
    if last_close < last_low["price"]:
        ev_type = "CHOCH (Bearish)" if last_low["label"] == "HL" else "BOS (Bearish)"
        events.append({
            "type": ev_type,
            "date": last_date,
            "level": last_low["price"],
            "explanation": f"Price closed below recent swing low ({last_low['price']:.2f}), signaling {ev_type}.",
        })
    return events


def detect_fvg(df: pd.DataFrame, max_zones: int = 5) -> List[Dict]:
    """Detect Fair Value Gaps (3-candle imbalances)."""
    fvgs: List[Dict] = []
    if len(df) < 3:
        return fvgs
    for i in range(2, len(df)):
        h_prev2 = float(df["High"].iloc[i - 2])
        l_prev2 = float(df["Low"].iloc[i - 2])
        h_curr = float(df["High"].iloc[i])
        l_curr = float(df["Low"].iloc[i])
        # Bullish FVG: candle[i].Low > candle[i-2].High
        if l_curr > h_prev2:
            fvgs.append({
                "type": "Bullish FVG",
                "start": df.index[i - 2],
                "end": df.index[-1],
                "low": h_prev2,
                "high": l_curr,
            })
        # Bearish FVG: candle[i].High < candle[i-2].Low
        elif h_curr < l_prev2:
            fvgs.append({
                "type": "Bearish FVG",
                "start": df.index[i - 2],
                "end": df.index[-1],
                "low": h_curr,
                "high": l_prev2,
            })
    return fvgs[-max_zones:]


def detect_supply_demand_and_ob(df: pd.DataFrame) -> Dict[str, List[Dict]]:
    """Detect Supply/Demand zones and Order Blocks from strong impulse candles."""
    zones = {"supply": [], "demand": [], "order_blocks": []}
    if len(df) < 20:
        return zones

    body = (df["Close"] - df["Open"]).abs()
    avg_body = float(body.rolling(14, min_periods=1).mean().iloc[-1]) or 1e-6

    for i in range(max(1, len(df) - 60), len(df) - 1):
        b = float(body.iloc[i])
        if b > 1.8 * avg_body:
            is_bull = df["Close"].iloc[i] > df["Open"].iloc[i]
            prev_o = float(df["Open"].iloc[i - 1])
            prev_c = float(df["Close"].iloc[i - 1])
            prev_h = float(df["High"].iloc[i - 1])
            prev_l = float(df["Low"].iloc[i - 1])
            if is_bull and prev_c < prev_o:
                zones["demand"].append({"start": df.index[i - 1], "end": df.index[-1], "low": prev_l, "high": prev_h})
                zones["order_blocks"].append({"type": "Bullish OB", "date": df.index[i - 1], "low": prev_l, "high": prev_h})
            elif not is_bull and prev_c > prev_o:
                zones["supply"].append({"start": df.index[i - 1], "end": df.index[-1], "low": prev_l, "high": prev_h})
                zones["order_blocks"].append({"type": "Bearish OB", "date": df.index[i - 1], "low": prev_l, "high": prev_h})

    zones["supply"] = zones["supply"][-3:]
    zones["demand"] = zones["demand"][-3:]
    zones["order_blocks"] = zones["order_blocks"][-4:]
    return zones


def detect_liquidity_sweeps(df: pd.DataFrame) -> List[Dict]:
    """Detect recent wick sweeps above prior high or below prior low followed by rejection."""
    sweeps: List[Dict] = []
    if len(df) < 15:
        return sweeps
    lookback = df.iloc[-15:-1]
    prior_high = float(lookback["High"].max())
    prior_low = float(lookback["Low"].min())
    last = df.iloc[-1]
    if float(last["High"]) > prior_high and float(last["Close"]) < prior_high:
        sweeps.append({"type": "Buy-Side Liquidity Sweep (Bearish)", "date": df.index[-1], "level": prior_high})
    if float(last["Low"]) < prior_low and float(last["Close"]) > prior_low:
        sweeps.append({"type": "Sell-Side Liquidity Sweep (Bullish)", "date": df.index[-1], "level": prior_low})
    return sweeps


def compute_fibonacci(df: pd.DataFrame, lookback: int = 60) -> Dict[str, float]:
    """Compute Fibonacci retracement & extension levels over recent swing range."""
    sub = df.tail(lookback)
    hi = float(sub["High"].max())
    lo = float(sub["Low"].min())
    diff = hi - lo
    return {
        "0.0% (High)": hi,
        "23.6%": hi - 0.236 * diff,
        "38.2%": hi - 0.382 * diff,
        "50.0%": hi - 0.500 * diff,
        "61.8% (Golden)": hi - 0.618 * diff,
        "78.6%": hi - 0.786 * diff,
        "100.0% (Low)": lo,
        "127.2% Ext": hi + 0.272 * diff,
        "161.8% Ext": hi + 0.618 * diff,
    }


def detect_candlestick_patterns(df: pd.DataFrame) -> List[Dict]:
    """Detect classic price-action candlestick patterns on the latest bars."""
    patterns: List[Dict] = []
    if len(df) < 2:
        return patterns
    c1, c2 = df.iloc[-2], df.iloc[-1]
    o1, cl1 = float(c1["Open"]), float(c1["Close"])
    o2, h2, l2, cl2 = float(c2["Open"]), float(c2["High"]), float(c2["Low"]), float(c2["Close"])
    body2 = abs(cl2 - o2)
    rng2 = max(h2 - l2, 1e-9)

    if cl1 < o1 and cl2 > o2 and cl2 >= o1 and o2 <= cl1:
        patterns.append({"pattern": "Bullish Engulfing", "bias": "Bullish", "explanation": "Current green candle completely engulfs prior red candle."})
    elif cl1 > o1 and cl2 < o2 and cl2 <= o1 and o2 >= cl1:
        patterns.append({"pattern": "Bearish Engulfing", "bias": "Bearish", "explanation": "Current red candle completely engulfs prior green candle."})

    lower_wick = min(o2, cl2) - l2
    upper_wick = h2 - max(o2, cl2)
    if lower_wick > 2.0 * body2 and upper_wick < 0.3 * rng2:
        patterns.append({"pattern": "Hammer / Bullish Pin Bar", "bias": "Bullish", "explanation": "Long lower wick shows strong buying rejection at lower prices."})
    elif upper_wick > 2.0 * body2 and lower_wick < 0.3 * rng2:
        patterns.append({"pattern": "Shooting Star / Bearish Pin Bar", "bias": "Bearish", "explanation": "Long upper wick shows strong selling rejection at higher prices."})
    elif body2 / rng2 < 0.12:
        patterns.append({"pattern": "Doji", "bias": "Neutral", "explanation": "Small body indicates indecision between buyers and sellers."})
    return patterns


def run_smc_analysis(df: pd.DataFrame) -> Dict:
    """Run full Wysetrade-inspired Smart Money & Price Action suite."""
    swings = detect_swings(df)
    bos_choch = detect_bos_choch(df, swings)
    fvgs = detect_fvg(df)
    zones = detect_supply_demand_and_ob(df)
    sweeps = detect_liquidity_sweeps(df)
    fibs = compute_fibonacci(df)
    candles = detect_candlestick_patterns(df)
    return {
        "swings": swings,
        "bos_choch": bos_choch,
        "fvgs": fvgs,
        "zones": zones,
        "sweeps": sweeps,
        "fibs": fibs,
        "candles": candles,
        "disclaimer": SMC_DISCLAIMER,
    }
