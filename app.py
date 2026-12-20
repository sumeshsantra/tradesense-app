"""AI Stock Predictor & Professional Trading Analytics Platform."""
from __future__ import annotations

import math
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from ai_engine import PREDICTOR_MODELS, run_ai_predictions, run_stock_predictor
from backtester import run_backtest
from charts import build_trading_chart
from indicators import add_all_indicators, analyze_signals
from market_data import (
    DATA_SOURCE_LABELS,
    TIMEFRAME_CONFIG,
    fetch_history,
    fetch_quote,
    is_crypto_symbol,
    load_company_profile,
    search_assets,
)
from paper_trading import execute_trade, get_account, get_holdings, get_position, get_trades, reset_account
from smc_analysis import run_smc_analysis

st.set_page_config(
    page_title="AI Stock Predictor & Trading Terminal",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Dark Trading Terminal CSS
st.markdown("""
<style>
    .stApp { background-color: #0b0f19; color: #e2e8f0; }
    [data-testid="stSidebar"] { background-color: #111827; border-right: 1px solid #1f2937; }
    .metric-card {
        background: #111827; border: 1px solid #1f2937; border-radius: 10px;
        padding: 14px 18px; margin-bottom: 10px;
    }
    .bull { color: #3dff9a; font-weight: 700; }
    .bear { color: #ff5c7a; font-weight: 700; }
    .muted { color: #94a3b8; font-size: 0.85rem; }
</style>
""", unsafe_allow_html=True)

if "selected_symbol" not in st.session_state:
    st.session_state["selected_symbol"] = "AAPL"
if "timeframe" not in st.session_state:
    st.session_state["timeframe"] = "1d"
if "watchlist" not in st.session_state:
    st.session_state["watchlist"] = ["AAPL", "NVDA", "RELIANCE.NS", "TCS.NS", "BTC-USD", "ETH-USD"]

PAGES = [
    "Home Dashboard",
    "Market Overview",
    "Stock Analysis",
    "Crypto Analysis",
    "AI Predictions",
    "Technical Analysis",
    "Smart Money Analysis",
    "Watchlist",
    "Paper Trading",
    "Portfolio",
    "Backtesting",
    "Settings",
]

with st.sidebar:
    st.title("Trading Terminal")
    page = st.radio("Navigation", PAGES, label_visibility="collapsed")
    st.divider()
    q = st.text_input("Search Symbol (NSE / BSE / US / Crypto)", placeholder="e.g. RELIANCE, AAPL, BTC-USD")
    mkt = st.selectbox("Market Filter", ["All", "India", "US", "Crypto", "Indices"])
    matches = search_assets(q, market_filter=mkt, limit=20)
    if matches:
        labels = [f"{m['symbol']} — {m['name']} ({m['market']})" for m in matches]
        choice = st.selectbox("Select Asset", labels, index=0)
        chosen_sym = matches[labels.index(choice)]["symbol"]
        if q.strip() and st.session_state.get("_last_search_choice") != chosen_sym:
            st.session_state["_last_search_choice"] = chosen_sym
            st.session_state["selected_symbol"] = chosen_sym
        if st.button("Load Asset", use_container_width=True, type="primary"):
            st.session_state["selected_symbol"] = chosen_sym
    st.session_state["timeframe"] = st.selectbox(
        "Timeframe,
        list(TIMEFRAME_CONFIG.keys()),
        index=list(TIMEFRAME_CONFIG.keys()).index(st.session_state["timeframe"]),
        format_func=lambda k: TIMEFRAME_CONFIG[k]["label"],
    )
    st.caption(f"Active: **{st.session_state['selected_symbol']}** | **{TIMEFRAME_CONFIG[st.session_state['timeframe']]['label']}**")


def _load_asset_data(symbol: str, tf: str):
    raw_df, source_note = fetch_history(symbol, timeframe=tf)
    if raw_df.empty:
        return raw_df, {}, {}, {}, source_note
    is_intra = TIMEFRAME_CONFIG[tf]["intraday"]
    df = add_all_indicators(raw_df, is_intraday=is_intra)
    quote = fetch_quote(symbol, raw_df)
    signals = analyze_signals(df)
    smc = run_smc_analysis(df)
    return df, quote, signals, smc, source_note


def _usd_rate(currency: str) -> float:
    """USD value of one unit of `currency`; NaN if unknown, which blocks the trade."""
    if currency == "USD":
        return 1.0
    pence = currency == "GBp"
    code = "GBP" if pence else str(currency).upper()
    fx_df, _ = fetch_history(f"{code}=X", "1d")  # units of `code` per 1 USD
    if fx_df.empty:
        return float("nan")
    per_usd = float(fx_df["Close"].iloc[-1]) * (100.0 if pence else 1.0)
    return 1.0 / per_usd if per_usd > 0 else float("nan")


def _price_usd(quote: dict) -> float:
    if not quote:
        return float("nan")
    return float(quote.get("price", float("nan"))) * _usd_rate(quote.get("currency", "USD"))


def _render_order_ticket(sym: str, quote: dict, key_prefix: str, compact: bool = False) -> None:
    """Render a reactive paper-trading order ticket with live totals and instant refresh."""
    flash = st.session_state.pop(f"_trade_flash_{key_prefix}", None)
    if flash is not None:
        ok_flash, msg_flash = flash
        if ok_flash:
            st.success(msg_flash)
        else:
            st.error(msg_flash)

    acc = get_account()
    pos = get_position(sym)
    held_qty = pos["qty"] if pos else 0.0
    avg_price = pos["avg_price"] if pos else 0.0

    curr_price = _price_usd(quote)
    price_valid = pd.notna(curr_price) and curr_price > 0
    native_curr = str(quote.get("currency", "USD")) if quote else "USD"
    native_price = quote.get("price") if quote else None

    if not compact:
        if price_valid:
            if native_curr != "USD" and native_price is not None:
                st.caption(f"Execution Price: **${curr_price:,.2f} USD** (converted from {native_curr} {native_price:,.2f})")
            else:
                st.caption(f"Execution Price: **${curr_price:,.2f} USD**")
        else:
            st.error(f"Unable to fetch a valid USD price for {sym}. Check market data or FX rate.")

    if pos:
        st.caption(f"Position: **{held_qty:.4f} {sym}** @ **${avg_price:,.2f}** avg")
    else:
        st.caption(f"Position: **0 {sym}**")

    side = st.radio("Order Side", ["BUY", "SELL"], horizontal=True, key=f"{key_prefix}_side")
    qty_key = f"{key_prefix}_qty_{sym}"
    if qty_key not in st.session_state:
        st.session_state[qty_key] = 1.0

    max_buy_qty = (acc["cash"] / curr_price) if (price_valid and curr_price > 0) else 0.0
    max_qty = max_buy_qty if side == "BUY" else held_qty

    def _set_max_qty():
        floored = math.floor(max_qty * 10000.0) / 10000.0
        if floored >= 0.0001:
            st.session_state[qty_key] = floored

    q_col1, q_col2 = st.columns([3, 1]) if not compact else (st.container(), None)
    qty = q_col1.number_input(
        "Quantity",
        min_value=0.0001,
        step=1.0,
        format="%.4f",
        key=qty_key,
    )
    if q_col2 is not None:
        q_col2.write("")
        q_col2.button(
            "Max",
            key=f"{key_prefix}_max_btn",
            on_click=_set_max_qty,
            disabled=max_qty < 0.0001,
            use_container_width=True,
        )

    est_total = (qty * curr_price) if price_valid else float("nan")
    if price_valid:
        st.caption(f"Est. Total: **${est_total:,.2f}** | Max {side}: **{max_qty:.4f}**")
    else:
        st.caption("Est. Total: **N/A**")

    can_submit = price_valid and qty > 0 and (
        (side == "BUY" and est_total <= acc["cash"] + 1e-9)
        or (side == "SELL" and qty <= held_qty + 1e-9)
    )
    if price_valid and side == "BUY" and est_total > acc["cash"] + 1e-9:
        st.warning(f"Insufficient cash (${acc['cash']:,.2f} available).")
    elif side == "SELL" and held_qty <= 1e-9:
        st.info(f"No {sym} holdings to sell.")
    elif side == "SELL" and qty > held_qty + 1e-9:
        st.warning(f"Only {held_qty:.4f} {sym} held.")

    btn_label = f"Execute {side} {sym}" + (f" @ ${curr_price:,.2f}" if price_valid and not compact else "")
    if st.button(btn_label, key=f"{key_prefix}_submit", type="primary", use_container_width=True, disabled=not can_submit):
        ok, msg = execute_trade(sym, side, qty, curr_price)
        st.session_state[f"_trade_flash_{key_prefix}"] = (ok, msg)
        st.rerun()


def _render_quote_banner(quote: dict, signals: dict, source_note: str):
    c1, c2, c3, c4, c5 = st.columns(5)
    curr = "₹" if quote.get("currency") == "INR" else "$"
    chg = quote.get("change_pct", 0.0)
    c1.metric("Price", f"{curr}{quote.get('price', 0):,.2f}", f"{chg:+.2f}%")
    c2.metric("Volume", f"{quote.get('volume', 0):,.0f}")
    mcap = quote.get("market_cap")
    c3.metric("Market Cap", f"{curr}{mcap/1e9:,.2f}B" if mcap else "N/A")
    c4.metric("RSI (14)", f"{signals.get('rsi', 50):.1f}")
    c5.metric("Trend", signals.get("trend", "Neutral"))
    st.caption(f"Data Source: {source_note}")


# ---------------- PAGES ----------------
sym = st.session_state["selected_symbol"]
tf = st.session_state["timeframe"]

if page == "Home Dashboard":
    # Top Indices Strip (Groww-style)
    idx_cols = st.columns(5)
    for idx_i, (idx_sym, idx_name) in enumerate([
        ("^NSEI", "NIFTY 50"), ("^BSESN", "SENSEX"), ("^NSEBANK", "BANK NIFTY"),
        ("^GSPC", "S&P 500"), ("BTC-USD", "BITCOIN"),
    ]):
        idf, _ = fetch_history(idx_sym, "1d")
        iq = fetch_quote(idx_sym, idf)
        curr_i = "₹" if iq.get("currency") == "INR" else "$"
        p_val = iq.get("price")
        if p_val is not None and math.isfinite(float(p_val)):
            idx_cols[idx_i].metric(idx_name, f"{curr_i}{p_val:,.2f}", f"{iq.get('change_pct', 0):+.2f}%")
        else:
            idx_cols[idx_i].metric(idx_name, "Offline", "Feed unavailable")

    # Main Search Bar on Front Page
    s_col1, s_col2 = st.columns([3, 1])
    top_q = s_col1.text_input("Search Stocks, Indices & Crypto (Yahoo Finance)", placeholder="Search e.g. RELIANCE, TCS, INFY, AAPL, TSLA, BTC-USD", key="home_top_search")
    if top_q.strip():
        top_matches = search_assets(top_q, market_filter="All", limit=10)
        if top_matches:
            top_labels = [f"{m['symbol']} — {m['name']} ({m['market']})" for m in top_matches]
            top_choice = s_col2.selectbox("Matches", top_labels, key="home_top_select")
            top_sym = top_matches[top_labels.index(top_choice)]["symbol"]
            if st.session_state.get("_last_home_search") != top_sym:
                st.session_state["_last_home_search"] = top_sym
                st.session_state["selected_symbol"] = top_sym
                sym = top_sym

    df, quote, signals, smc, source_note = _load_asset_data(sym, tf)
    if df.empty:
        st.error(f"Could not load market data for {sym} ({tf}). Try another timeframe or symbol.")
    else:
        prof = load_company_profile(sym)
        st.subheader(f"{prof.get('name', sym)} ({sym})")
        _render_quote_banner(quote, signals, source_note)

        # Quick Timeframe Buttons (Groww-style)
        tf_cols = st.columns(6)
        for t_i, (t_key, t_lbl) in enumerate([("15m", "15m"), ("1h", "1H"), ("1d", "1D"), ("1wk", "1W"), ("1mo", "1M")]):
            if tf_cols[t_i].button(t_lbl, use_container_width=True, type="primary" if tf == t_key else "secondary", key=f"tf_btn_{t_key}"):
                st.session_state["timeframe"] = t_key
                st.rerun()

        # Left: Chart | Right: Quick Buy / Sell Panel (Groww-style)
        chart_col, order_col = st.columns([3, 1])
        with chart_col:
            c1, c2, c3, c4 = st.columns([1.2, 2.8, 0.8, 0.8])
            chart_type = c1.selectbox("Chart Type", ["Candlestick", "Heikin-Ashi", "Line", "Area", "Bar"], key="home_chart_type")
            overlays = c2.multiselect(
                "Overlays",
                ["EMA_9", "EMA_20", "EMA_50", "EMA_200", "SMA_20", "SMA_50", "Bollinger Bands", "VWAP", "Support & Resistance"],
                default=["EMA_20", "EMA_50", "Support & Resistance"],
                key="home_overlays",
            )
            show_rsi = c3.checkbox("RSI", value=True, key="home_rsi")
            show_macd = c4.checkbox("MACD", value=False, key="home_macd")
            fig = build_trading_chart(
                df, sym, chart_type=chart_type,
                overlays=overlays,
                show_volume=True, show_rsi=show_rsi, show_macd=show_macd,
                support=signals.get("support"), resistance=signals.get("resistance"),
            )
            st.plotly_chart(fig, use_container_width=True)

        with order_col:
            st.markdown("### Quick Order")
            acc = get_account()
            st.caption(f"Available Cash: **${acc['cash']:,.2f}**")
            _render_order_ticket(sym, quote, key_prefix="home", compact=True)

        tab_data, tab_profile = st.tabs(["Stock Data (OHLCV & Indicators)", "Company Profile"])
        with tab_data:
            cols_to_show = [c for c in ["Open", "High", "Low", "Close", "Volume", "EMA_20", "EMA_50", "RSI"] if c in df.columns]
            st.dataframe(df[cols_to_show].tail(30).sort_index(ascending=False), use_container_width=True)
        with tab_profile:
            st.write(f"**Name:** {prof['name']} | **Sector:** {prof['sector']} | **Industry:** {prof['industry']}")
            if prof["summary"]:
                st.write(prof["summary"])

elif page == "Market Overview":
    st.header("Global Market Overview (India, US & Crypto)")
    benchmarks = ["^NSEI", "^BSESN", "^GSPC", "^IXIC", "BTC-USD", "ETH-USD"]
    cols = st.columns(3)
    for idx, b in enumerate(benchmarks):
        bdf, _ = fetch_history(b, "1d")
        bq = fetch_quote(b, bdf)
        curr = "₹" if bq.get("currency") == "INR" else "$"
        cols[idx % 3].metric(b, f"{curr}{bq.get('price', 0):,.2f}", f"{bq.get('change_pct', 0):+.2f}%")
    st.info("Select any asset in the sidebar to inspect full charts, AI forecasts, and Smart Money structure.")

elif page in ("Stock Analysis", "Crypto Analysis"):
    if page == "Crypto Analysis" and not is_crypto_symbol(sym):
        sym = "BTC-USD"
        st.session_state["selected_symbol"] = sym
    st.header(f"{page}: {sym}")
    df, quote, signals, smc, source_note = _load_asset_data(sym, tf)
    if df.empty:
        st.error(f"No data available for {sym} on {tf}.")
    else:
        _render_quote_banner(quote, signals, source_note)
        c1, c2 = st.columns([1, 3])
        chart_type = c1.selectbox("Chart Type", ["Candlestick", "Heikin-Ashi", "Line", "Area", "Bar"])
        overlays = c2.multiselect(
            "Overlays",
            ["EMA_9", "EMA_20", "EMA_50", "EMA_200", "SMA_20", "SMA_50", "Bollinger Bands", "VWAP", "Support & Resistance"],
            default=["EMA_20", "EMA_50", "Support & Resistance"],
        )
        show_rsi = st.checkbox("Show RSI", value=True)
        show_macd = st.checkbox("Show MACD", value=True)
        fig = build_trading_chart(
            df, sym, chart_type=chart_type, overlays=overlays,
            show_volume=True, show_rsi=show_rsi, show_macd=show_macd,
            support=signals.get("support"), resistance=signals.get("resistance"),
        )
        st.plotly_chart(fig, use_container_width=True)
        prof = load_company_profile(sym)
        with st.expander("Asset Profile"):
            st.write(f"**Name:** {prof['name']} | **Sector:** {prof['sector']} | **Industry:** {prof['industry']}")
            if prof["summary"]:
                st.write(prof["summary"])

elif page == "AI Predictions":
    st.header(f"AI Stock Predictor: {sym} ({TIMEFRAME_CONFIG[tf]['label']})")
    st.caption("Pick a stock from the sidebar, choose AI models and test split, and view next-bar forecasts. Educational only, not financial advice.")
    df, quote, signals, smc, source_note = _load_asset_data(sym, tf)
    if df.empty:
        st.error("No data available for AI training.")
    else:
        col_ctrl1, col_ctrl2 = st.columns([1, 2])
        with col_ctrl1:
            test_pct = st.slider("Test %", 10, 40, 20, key="sp_test_pct")
        with col_ctrl2:
            chosen_models = st.multiselect(
                "Models",
                list(PREDICTOR_MODELS.keys()),
                default=list(PREDICTOR_MODELS.keys()),
                key="sp_models",
            )

        with st.spinner("Training AI models..."):
            sp_res = run_stock_predictor(df, chosen_models=chosen_models, test_pct=test_pct)

        if "error" in sp_res:
            st.warning(sp_res["error"])
        else:
            last_close = sp_res["last_close"]
            res_map = sp_res["res"]
            acc_map = sp_res["acc"]
            best_model = sp_res["best"]
            base_acc = sp_res["base_acc"]
            ups = sp_res["ups"]
            total_m = sp_res["total_models"]

            st.markdown(
                f"""
                <style>
                .sp-pill{{display:inline-block;padding:6px 12px;border-radius:999px;background:#1f2937;color:#fff;font-size:13px;margin-right:8px;margin-bottom:10px}}
                .sp-grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:12px;margin:10px 0}}
                .sp-card{{background:#111827;border:1px solid #1f2937;border-radius:12px;padding:14px 16px}}
                .sp-card.best{{border-color:#38bdf8;box-shadow:0 0 0 1px #38bdf8 inset}}
                .sp-card .n{{color:#9ca3af;font-size:12px;text-transform:uppercase;letter-spacing:.06em}}
                .sp-card .v{{font-size:24px;font-weight:700;margin:6px 0 2px;color:#fff}}
                .sp-card .s{{font-size:14px;font-weight:600}}
                .sp-up{{color:#22c55e}}.sp-down{{color:#ef4444}}
                .sp-note{{color:#9ca3af;font-size:12px;margin-top:6px}}
                </style>
                <span class="sp-pill">{ups} of {total_m} models say UP</span>
                <span class="sp-pill">Best on test data: {best_model}</span>
                <span class="sp-pill">Last close: {last_close:,.2f} · {sp_res['num_bars']} bars</span>
                """,
                unsafe_allow_html=True,
            )

            cards_html = []
            for name, (_, ret) in res_map.items():
                pred_price = last_close * (1 + ret)
                cls = "sp-up" if ret >= 0 else "sp-down"
                arrow = "▲" if ret >= 0 else "▼"
                best_cls = " best" if name == best_model else ""
                cards_html.append(
                    f'<div class="sp-card{best_cls}"><div class="n">{name}</div>'
                    f'<div class="v">{pred_price:,.2f}</div>'
                    f'<div class="s {cls}">{arrow} {ret * 100:+.2f}%</div>'
                    f'<div class="sp-note">Test direction accuracy {acc_map[name] * 100:.1f}% (always-up: {base_acc * 100:.1f}%)</div></div>'
                )
            st.markdown(f'<div class="sp-grid">{"".join(cards_html)}</div>', unsafe_allow_html=True)
            st.caption("Highlighted card = highest direction accuracy on unseen data. Educational only, not financial advice.")

            colors = ["#38bdf8", "#a78bfa", "#f472b6", "#fbbf24", "#34d399", "#f97316", "#f43f5e", "#a3e635"]

            def _style_sp(fig, title_txt, h=420):
                fig.update_layout(
                    template="plotly_dark",
                    paper_bgcolor="#0b1220",
                    plot_bgcolor="#0b1220",
                    title=title_txt,
                    height=h,
                    margin=dict(l=40, r=20, t=55, b=40),
                    legend=dict(orientation="h", y=1.1),
                    xaxis_rangeslider_visible=False,
                )
                return fig

            c_ch1, c_ch2 = st.columns(2)
            with c_ch1:
                f0 = go.Figure(go.Scatter(x=df.index, y=df["Close"], name="Close", line=dict(color="#38bdf8")))
                f0.update_yaxes(type="log")
                st.plotly_chart(_style_sp(f0, "All-time price (log scale)"), use_container_width=True)
            with c_ch2:
                f3 = go.Figure(
                    go.Bar(
                        x=list(res_map.keys()),
                        y=[r * 100 for _, r in res_map.values()],
                        marker_color=["#38bdf8" if r >= 0 else "#f97316" for _, r in res_map.values()],
                    )
                )
                f3.update_yaxes(title="Predicted change %")
                st.plotly_chart(_style_sp(f3, "Next-bar forecast by model"), use_container_width=True)

            rec = df.tail(120)
            f1 = go.Figure(
                go.Candlestick(
                    x=rec.index,
                    open=rec["Open"],
                    high=rec["High"],
                    low=rec["Low"],
                    close=rec["Close"],
                    name="Price",
                )
            )
            nxt = df.index[-1] + pd.tseries.offsets.BDay(1)
            for i, (n, (_, r)) in enumerate(res_map.items()):
                f1.add_trace(
                    go.Scatter(
                        x=[nxt],
                        y=[last_close * (1 + r)],
                        mode="markers",
                        name=n,
                        marker=dict(size=12, color=colors[i % len(colors)], line=dict(width=1, color="white")),
                    )
                )
            st.plotly_chart(_style_sp(f1, "Recent price and next-bar forecasts"), use_container_width=True)

            test_idx = sp_res["test_index"]
            tc = df["Close"].loc[test_idx]
            actual = sp_res["actual"]
            f2 = go.Figure(
                go.Scatter(
                    x=test_idx[-150:],
                    y=(tc * (1 + actual)).iloc[-150:],
                    name="Actual",
                    line=dict(color="white", width=2),
                )
            )
            for i, (n, (p, _)) in enumerate(res_map.items()):
                f2.add_trace(
                    go.Scatter(
                        x=test_idx[-150:],
                        y=(tc * (1 + p)).iloc[-150:],
                        name=n,
                        line=dict(color=colors[i % len(colors)], width=1.3, dash="dot"),
                    )
                )
            st.plotly_chart(_style_sp(f2, "Predicted vs actual next-bar close (unseen test period)"), use_container_width=True)

elif page == "Technical Analysis":
    st.header(f"Technical Analysis Dashboard: {sym}")
    df, quote, signals, smc, source_note = _load_asset_data(sym, tf)
    if df.empty:
        st.error("No data available.")
    else:
        _render_quote_banner(quote, signals, source_note)
        last = df.iloc[-1]
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("EMA 9 / 20", f"{last['EMA_9']:.2f} / {last['EMA_20']:.2f}")
        c2.metric("EMA 50 / 200", f"{last['EMA_50']:.2f} / {last['EMA_200']:.2f}")
        c3.metric("ATR (14)", f"{signals['atr']:.2f}")
        c4.metric("Volatility (Ann.)", f"{signals['volatility']:.1f}%")
        st.subheader("Indicator Signal Explanations")
        for s in signals["signals"]:
            st.markdown(f"**{s['indicator']} ({s['bias']})**: {s['reason']}")

elif page == "Smart Money Analysis":
    st.header(f"Smart Money & Price Action Analysis (Wysetrade-Inspired): {sym}")
    df, quote, signals, smc, source_note = _load_asset_data(sym, tf)
    if df.empty:
        st.error("No data available.")
    else:
        st.info(smc["disclaimer"])
        smc_overlays = st.multiselect(
            "Smart Money Overlays",
            ["Market Structure", "Supply & Demand", "Fair Value Gaps", "Fibonacci", "Support & Resistance"],
            default=["Market Structure", "Supply & Demand", "Fair Value Gaps", "Fibonacci"],
        )
        fig = build_trading_chart(
            df, sym, chart_type="Candlestick", overlays=smc_overlays,
            smc_data=smc, support=signals.get("support"), resistance=signals.get("resistance"),
        )
        st.plotly_chart(fig, use_container_width=True)

        c1, c2 = st.columns(2)
        with c1:
            st.subheader("BOS & CHOCH Events")
            for ev in smc["bos_choch"] or [{"type": "None", "explanation": "No recent BOS/CHOCH on latest bar."}]:
                st.write(f"- **{ev['type']}**: {ev['explanation']}")
            st.subheader("Candlestick Patterns")
            for cp in smc["candles"] or [{"pattern": "None", "bias": "Neutral", "explanation": "No major reversal candle on latest bar."}]:
                st.write(f"- **{cp['pattern']} ({cp['bias']})**: {cp['explanation']}")
        with c2:
            st.subheader("Fibonacci Levels")
            st.dataframe(pd.DataFrame(list(smc["fibs"].items()), columns=["Level", "Price"]), use_container_width=True)
            st.subheader("Risk-to-Reward Calculator")
            entry = st.number_input("Entry Price", value=float(quote.get("price", 100.0)))
            sl = st.number_input("Stop Loss", value=float(quote.get("price", 100.0)) * 0.97)
            tp = st.number_input("Take Profit", value=float(quote.get("price", 100.0)) * 1.06)
            risk = abs(entry - sl)
            reward = abs(tp - entry)
            rr = reward / risk if risk > 0 else 0.0
            st.metric("Risk-to-Reward Ratio", f"1 : {rr:.2f}")

elif page == "Watchlist":
    st.header("Watchlist")
    new_sym = st.text_input("Add Symbol to Watchlist", placeholder="e.g. MSFT, INFY.NS, SOL-USD")
    if st.button("Add") and new_sym.strip():
        s_up = new_sym.strip().upper()
        if s_up not in st.session_state["watchlist"]:
            st.session_state["watchlist"].append(s_up)
    rows = []
    for w in st.session_state["watchlist"]:
        wdf, _ = fetch_history(w, "1d")
        wq = fetch_quote(w, wdf)
        rows.append({"Symbol": w, "Price": wq.get("price", 0), "Change %": wq.get("change_pct", 0), "Source": wq.get("source", "")})
    st.dataframe(pd.DataFrame(rows), use_container_width=True)

elif page == "Paper Trading":
    st.header("Paper Trading Simulator (Virtual Money Only)")
    acc = get_account()
    df, quote, _, _, _ = _load_asset_data(sym, tf)
    curr_price = _price_usd(quote)
    pos = get_position(sym)
    pos_qty = pos["qty"] if pos else 0.0
    pos_upnl = ((curr_price - pos["avg_price"]) * pos_qty) if (pos and pd.notna(curr_price)) else 0.0

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Virtual Cash Available", f"${acc['cash']:,.2f}")
    c2.metric(f"Held ({sym})", f"{pos_qty:.4f}")
    c3.metric(f"Unrealized P&L ({sym})", f"${pos_upnl:,.2f}")
    c4.metric("Realized P&L", f"${acc['realized_pnl']:,.2f}")

    st.subheader(f"Place Order: {sym}")
    _render_order_ticket(sym, quote, key_prefix="pt", compact=False)

    tab_orders, tab_holdings = st.tabs(["Recent Transactions", "Open Holdings"])
    with tab_orders:
        trades_df = get_trades()
        if trades_df.empty:
            st.info("No paper trades executed yet.")
        else:
            st.dataframe(trades_df, use_container_width=True)
    with tab_holdings:
        holdings_df = get_holdings()
        if holdings_df.empty:
            st.info("No open holdings.")
        else:
            st.dataframe(holdings_df, use_container_width=True)

    with st.expander("Account Reset"):
        st.caption("Reset virtual cash to $100,000.00 and clear all holdings and trade history.")
        if st.button("Reset Paper Trading Account ($100,000)", key="pt_reset_btn"):
            reset_account(100_000.0)
            st.session_state["_trade_flash_pt"] = (True, "Paper trading account reset to $100,000.00.")
            st.rerun()

elif page == "Portfolio":
    st.header("Virtual Portfolio & P&L")
    acc = get_account()
    holdings = get_holdings()
    unrealized_total = 0.0
    market_val_total = 0.0
    if not holdings.empty:
        prices = []
        values = []
        pnls = []
        ret_pcts = []
        for _, row in holdings.iterrows():
            hdf, _ = fetch_history(row["symbol"], "1d")
            hq = fetch_quote(row["symbol"], hdf)
            p = _price_usd(hq)
            if not pd.notna(p):
                st.warning(f"No price or exchange rate for {row['symbol']}; valued at cost.")
                p = float(row["avg_price"])
            qty_val = float(row["qty"])
            avg_val = float(row["avg_price"])
            mval = p * qty_val
            upnl = (p - avg_val) * qty_val
            rpct = ((p - avg_val) / avg_val * 100.0) if avg_val > 0 else 0.0
            prices.append(p)
            values.append(mval)
            pnls.append(upnl)
            ret_pcts.append(rpct)
            unrealized_total += upnl
            market_val_total += mval
        holdings["Current Price"] = prices
        holdings["Market Value"] = values
        holdings["Unrealized P&L"] = pnls
        holdings["Return %"] = ret_pcts

    total_equity = acc["cash"] + market_val_total
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Total Equity", f"${total_equity:,.2f}")
    c2.metric("Cash", f"${acc['cash']:,.2f}")
    c3.metric("Holdings Value", f"${market_val_total:,.2f}")
    c4.metric("Unrealized P&L", f"${unrealized_total:,.2f}")
    c5.metric("Realized P&L", f"${acc['realized_pnl']:,.2f}")
    if holdings.empty:
        st.info("No open positions yet. Place a trade in Paper Trading to get started.")
    else:
        st.dataframe(holdings, use_container_width=True)

elif page == "Backtesting":
    st.header(f"Historical Strategy Backtesting: {sym}")
    df, quote, signals, smc, source_note = _load_asset_data(sym, tf)
    if df.empty:
        st.error("No data available for backtesting.")
    else:
        c1, c2, c3 = st.columns(3)
        strat = c1.selectbox("Strategy", ["EMA 9/20 Crossover", "RSI Mean Reversion", "MACD Momentum", "Bollinger Breakout"])
        cap = c2.number_input("Initial Capital", min_value=1000.0, value=100000.0, step=5000.0)
        comm = c3.number_input("Commission %", min_value=0.0, value=0.1, step=0.05)
        c4, c5 = st.columns(2)
        sl_pct = c4.number_input("Stop Loss %", min_value=0.5, value=3.0, step=0.5)
        tp_pct = c5.number_input("Take Profit %", min_value=0.5, value=6.0, step=0.5)

        bt = run_backtest(df, strategy=strat, initial_capital=cap, stop_loss_pct=sl_pct, take_profit_pct=tp_pct, commission_pct=comm)
        if "error" in bt:
            st.warning(bt["error"])
        else:
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Total Return", f"{bt['total_return_pct']:+.2f}%")
            m2.metric("Win Rate", f"{bt['win_rate_pct']:.1f}% ({bt['num_trades']} trades)")
            m3.metric("Max Drawdown", f"{bt['max_drawdown_pct']:.2f}%")
            m4.metric("Profit Factor", f"{bt['profit_factor']:.2f}")

            eq_fig = go.Figure(go.Scatter(x=bt["equity_curve"].index, y=bt["equity_curve"].values, mode="lines", name="Equity", line=dict(color="#3dff9a", width=2)))
            eq_fig.update_layout(template="plotly_dark", paper_bgcolor="#0b0f19", plot_bgcolor="#0b0f19", height=360, title="Equity Curve")
            st.plotly_chart(eq_fig, use_container_width=True)
            st.dataframe(bt["trades"], use_container_width=True)

elif page == "Settings":
    st.header("Settings & Data Disclosures")
    st.subheader("Free Data Sources & Limitations")
    st.write(f"- **Stocks (NSE/BSE/US):** {DATA_SOURCE_LABELS['stocks']}")
    st.write(f"- **Crypto:** {DATA_SOURCE_LABELS['crypto']}")
    st.subheader("Paper Trading Account")
    if st.button("Reset Paper Trading Account ($100,000)"):
        reset_account(100_000.0)
        st.success("Paper trading account reset to $100,000.00.")
