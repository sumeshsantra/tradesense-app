"""Historical Strategy Backtester (no look-ahead bias, realistic commission & SL/TP)."""
from __future__ import annotations

from typing import Dict, List

import numpy as np
import pandas as pd


def run_backtest(
    df: pd.DataFrame,
    strategy: str = "EMA 9/20 Crossover",
    initial_capital: float = 100_000.0,
    stop_loss_pct: float = 3.0,
    take_profit_pct: float = 6.0,
    commission_pct: float = 0.1,
) -> Dict:
    """Run bar-by-bar backtest evaluating signals on bar i-1 and executing on bar i."""
    if len(df) < 30:
        return {"error": "Need at least 30 bars for backtesting."}

    capital = float(initial_capital)
    position_qty = 0.0
    entry_price = 0.0
    equity_curve: List[float] = [capital]
    trades: List[Dict] = []

    for i in range(2, len(df)):
        prev = df.iloc[i - 1]
        prev2 = df.iloc[i - 2]
        bar = df.iloc[i]
        price = float(bar["Close"])
        high = float(bar["High"])
        low = float(bar["Low"])
        date = df.index[i]

        # Check SL / TP if in position
        if position_qty > 0:
            sl_price = entry_price * (1.0 - stop_loss_pct / 100.0)
            tp_price = entry_price * (1.0 + take_profit_pct / 100.0)
            exit_price = None
            reason = ""
            if low <= sl_price:
                exit_price, reason = sl_price, "Stop Loss"
            elif high >= tp_price:
                exit_price, reason = tp_price, "Take Profit"

            if exit_price is not None:
                proceeds = position_qty * exit_price * (1.0 - commission_pct / 100.0)
                pnl = proceeds - (position_qty * entry_price)
                capital += proceeds
                trades.append({"Date": date, "Action": f"SELL ({reason})", "Price": exit_price, "PnL": pnl})
                position_qty = 0.0
                entry_price = 0.0

        # Evaluate strategy signal on prior closed bar (prev) — no look-ahead bias
        buy_sig, sell_sig = False, False
        if strategy == "EMA 9/20 Crossover":
            buy_sig = prev2["EMA_9"] <= prev2["EMA_20"] and prev["EMA_9"] > prev["EMA_20"]
            sell_sig = prev2["EMA_9"] >= prev2["EMA_20"] and prev["EMA_9"] < prev["EMA_20"]
        elif strategy == "RSI Mean Reversion":
            buy_sig = prev["RSI"] <= 30
            sell_sig = prev["RSI"] >= 70
        elif strategy == "MACD Momentum":
            buy_sig = prev2["MACD"] <= prev2["MACD_Signal"] and prev["MACD"] > prev["MACD_Signal"]
            sell_sig = prev2["MACD"] >= prev2["MACD_Signal"] and prev["MACD"] < prev["MACD_Signal"]
        elif strategy == "Bollinger Breakout":
            buy_sig = prev["Close"] <= prev["BB_Lower"]
            sell_sig = prev["Close"] >= prev["BB_Upper"]

        if buy_sig and position_qty == 0.0 and capital > 0:
            cost_factor = 1.0 + commission_pct / 100.0
            position_qty = capital / (price * cost_factor)
            entry_price = price
            capital = 0.0
            trades.append({"Date": date, "Action": "BUY", "Price": price, "PnL": 0.0})
        elif sell_sig and position_qty > 0:
            proceeds = position_qty * price * (1.0 - commission_pct / 100.0)
            pnl = proceeds - (position_qty * entry_price)
            capital += proceeds
            trades.append({"Date": date, "Action": "SELL (Signal)", "Price": price, "PnL": pnl})
            position_qty = 0.0
            entry_price = 0.0

        equity_curve.append(capital + position_qty * price)

    final_equity = equity_curve[-1]
    total_return_pct = (final_equity / initial_capital - 1.0) * 100.0
    eq_series = pd.Series(equity_curve, index=df.index[1:])
    roll_max = eq_series.cummax()
    max_dd_pct = float(((eq_series / roll_max) - 1.0).min() * 100.0)

    closed_pnls = [t["PnL"] for t in trades if t["Action"].startswith("SELL")]
    wins = [p for p in closed_pnls if p > 0]
    losses = [abs(p) for p in closed_pnls if p < 0]
    win_rate = (len(wins) / len(closed_pnls) * 100.0) if closed_pnls else 0.0
    profit_factor = (sum(wins) / sum(losses)) if losses else (float("inf") if wins else 0.0)

    return {
        "final_equity": final_equity,
        "total_return_pct": total_return_pct,
        "max_drawdown_pct": max_dd_pct,
        "win_rate_pct": win_rate,
        "profit_factor": profit_factor,
        "num_trades": len(closed_pnls),
        "equity_curve": eq_series,
        "trades": pd.DataFrame(trades),
    }
