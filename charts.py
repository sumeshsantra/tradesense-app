"""Professional TradingView-style Plotly charting engine."""
from __future__ import annotations

from typing import Dict, List, Optional

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from indicators import compute_heikin_ashi

BULL_COLOR = "#00e676"
BEAR_COLOR = "#ff1744"
BG_COLOR = "#0b0f19"
GRID_COLOR = "rgba(255,255,255,0.06)"


def build_trading_chart(
    df: pd.DataFrame,
    symbol: str,
    chart_type: str = "Candlestick",
    overlays: Optional[List[str]] = None,
    show_volume: bool = True,
    show_rsi: bool = False,
    show_macd: bool = False,
    smc_data: Optional[Dict] = None,
    support: Optional[float] = None,
    resistance: Optional[float] = None,
) -> go.Figure:
    """Build an interactive dark-mode Plotly trading chart with optional SMC & indicator overlays."""
    overlays = overlays or []
    rows = 1 + int(show_volume) + int(show_rsi) + int(show_macd)
    row_heights = [0.58]
    if show_volume:
        row_heights.append(0.14)
    if show_rsi:
        row_heights.append(0.14)
    if show_macd:
        row_heights.append(0.14)

    # Normalize heights
    total_h = sum(row_heights)
    row_heights = [h / total_h for h in row_heights]

    fig = make_subplots(
        rows=rows, cols=1, shared_xaxes=True,
        vertical_spacing=0.03, row_heights=row_heights,
    )

    # Main price trace
    if chart_type == "Heikin-Ashi":
        ha = compute_heikin_ashi(df)
        fig.add_trace(go.Candlestick(
            x=ha.index, open=ha["HA_Open"], high=ha["HA_High"], low=ha["HA_Low"], close=ha["HA_Close"],
            name=f"{symbol} (Heikin-Ashi)",
            increasing_line_color=BULL_COLOR, decreasing_line_color=BEAR_COLOR,
        ), row=1, col=1)
    elif chart_type == "Line":
        fig.add_trace(go.Scatter(
            x=df.index, y=df["Close"], mode="lines", name=symbol,
            line=dict(color="#38bdf8", width=2),
        ), row=1, col=1)
    elif chart_type == "Area":
        fig.add_trace(go.Scatter(
            x=df.index, y=df["Close"], mode="lines", name=symbol,
            fill="tozeroy", line=dict(color="#38bdf8", width=2),
            fillcolor="rgba(56, 189, 248, 0.12)",
        ), row=1, col=1)
    elif chart_type == "Bar":
        fig.add_trace(go.Ohlc(
            x=df.index, open=df["Open"], high=df["High"], low=df["Low"], close=df["Close"],
            name=symbol, increasing_line_color=BULL_COLOR, decreasing_line_color=BEAR_COLOR,
        ), row=1, col=1)
    else:
        fig.add_trace(go.Candlestick(
            x=df.index, open=df["Open"], high=df["High"], low=df["Low"], close=df["Close"],
            name=symbol, increasing_line_color=BULL_COLOR, decreasing_line_color=BEAR_COLOR,
        ), row=1, col=1)

    # Moving averages & Bollinger / VWAP overlays
    ma_colors = {
        "EMA_9": "#facc15", "EMA_20": "#38bdf8", "EMA_50": "#a855f7", "EMA_200": "#f97316",
        "SMA_20": "#22d3ee", "SMA_50": "#c084fc", "SMA_200": "#fb923c", "VWAP": "#ec4899",
    }
    for col, color in ma_colors.items():
        if col in overlays and col in df.columns and df[col].notna().any():
            fig.add_trace(go.Scatter(
                x=df.index, y=df[col], mode="lines", name=col.replace("_", " "),
                line=dict(color=color, width=1.4),
            ), row=1, col=1)

    if "Bollinger Bands" in overlays and "BB_Upper" in df.columns:
        fig.add_trace(go.Scatter(x=df.index, y=df["BB_Upper"], mode="lines", name="BB Upper",
                                 line=dict(color="rgba(148,163,184,0.6)", width=1, dash="dot")), row=1, col=1)
        fig.add_trace(go.Scatter(x=df.index, y=df["BB_Lower"], mode="lines", name="BB Lower",
                                 line=dict(color="rgba(148,163,184,0.6)", width=1, dash="dot"),
                                 fill="tonexty", fillcolor="rgba(148,163,184,0.06)"), row=1, col=1)

    if "Support & Resistance" in overlays and support and resistance:
        fig.add_hline(y=support, line_dash="dash", line_color=BULL_COLOR, annotation_text=f"Support {support:.2f}", row=1, col=1)
        fig.add_hline(y=resistance, line_dash="dash", line_color=BEAR_COLOR, annotation_text=f"Resistance {resistance:.2f}", row=1, col=1)

    # Smart Money & Price Action Overlays
    if smc_data:
        if "Market Structure" in overlays:
            for pt in smc_data.get("swings", {}).get("highs", []) + smc_data.get("swings", {}).get("lows", []):
                fig.add_annotation(
                    x=pt["date"], y=pt["price"], text=pt["label"], showarrow=True,
                    arrowhead=2, arrowsize=0.8, font=dict(size=10, color="#f8fafc"),
                    bgcolor="#1e293b", bordercolor="#475569", row=1, col=1,
                )
        if "Supply & Demand" in overlays:
            for z in smc_data.get("zones", {}).get("demand", []):
                fig.add_hrect(y0=z["low"], y1=z["high"], fillcolor="rgba(0,230,118,0.12)",
                              line_width=0, annotation_text="Demand", row=1, col=1)
            for z in smc_data.get("zones", {}).get("supply", []):
                fig.add_hrect(y0=z["low"], y1=z["high"], fillcolor="rgba(255,23,68,0.12)",
                              line_width=0, annotation_text="Supply", row=1, col=1)
        if "Fair Value Gaps" in overlays:
            for fvg in smc_data.get("fvgs", []):
                col = "rgba(56,189,248,0.15)" if "Bullish" in fvg["type"] else "rgba(249,115,22,0.15)"
                fig.add_hrect(y0=fvg["low"], y1=fvg["high"], fillcolor=col, line_width=0, row=1, col=1)
        if "Fibonacci" in overlays:
            for lbl, val in smc_data.get("fibs", {}).items():
                if any(k in lbl for k in ("38.2%", "50.0%", "61.8%")):
                    fig.add_hline(y=val, line_dash="dot", line_color="rgba(250,204,21,0.5)",
                                  annotation_text=f"Fib {lbl}", row=1, col=1)

    curr_row = 2
    if show_volume and "Volume" in df.columns:
        colors = [BULL_COLOR if c >= o else BEAR_COLOR for c, o in zip(df["Close"], df["Open"])]
        fig.add_trace(go.Bar(x=df.index, y=df["Volume"], name="Volume", marker_color=colors, opacity=0.7), row=curr_row, col=1)
        curr_row += 1

    if show_rsi and "RSI" in df.columns:
        fig.add_trace(go.Scatter(x=df.index, y=df["RSI"], name="RSI (14)", line=dict(color="#a855f7", width=1.6)), row=curr_row, col=1)
        fig.add_hline(y=70, line_dash="dash", line_color=BEAR_COLOR, row=curr_row, col=1)
        fig.add_hline(y=30, line_dash="dash", line_color=BULL_COLOR, row=curr_row, col=1)
        curr_row += 1

    if show_macd and "MACD" in df.columns:
        fig.add_trace(go.Scatter(x=df.index, y=df["MACD"], name="MACD", line=dict(color="#38bdf8", width=1.4)), row=curr_row, col=1)
        fig.add_trace(go.Scatter(x=df.index, y=df["MACD_Signal"], name="Signal", line=dict(color="#f97316", width=1.4)), row=curr_row, col=1)
        hist_colors = [BULL_COLOR if v >= 0 else BEAR_COLOR for v in df["MACD_Hist"].fillna(0)]
        fig.add_trace(go.Bar(x=df.index, y=df["MACD_Hist"], name="MACD Hist", marker_color=hist_colors, opacity=0.6), row=curr_row, col=1)

    fig.update_layout(
        template="plotly_dark",
        paper_bgcolor=BG_COLOR,
        plot_bgcolor=BG_COLOR,
        height=680 if rows > 1 else 540,
        margin=dict(l=12, r=12, t=36, b=12),
        xaxis_rangeslider_visible=False,
        legend=dict(orientation="h", yanchor="bottom", y=1.01, xanchor="right", x=1),
        hovermode="x unified",
    )
    fig.update_xaxes(gridcolor=GRID_COLOR)
    fig.update_yaxes(gridcolor=GRID_COLOR)
    return fig
