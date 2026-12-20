const PAGES = [
  { id: "command", label: "Command Center" },
  { id: "markets", label: "Global Markets" },
  { id: "scanner", label: "Stock Scanner" },
  { id: "stock", label: "Stock Analysis" },
  { id: "crypto", label: "Crypto Intelligence" },
  { id: "ai", label: "AI Predictions" },
  { id: "tech", label: "Technical Analysis" },
  { id: "smc", label: "Smart Money Analysis" },
  { id: "watchlist", label: "Watchlists" },
  { id: "paper", label: "Paper Trading", badgeId: "navOpenBadge" },
  { id: "portfolio", label: "Portfolio" },
  { id: "backtest", label: "Backtesting" },
  { id: "settings", label: "Settings" },
];

const CRYPTO_DEFAULTS = ["BTC-USD", "ETH-USD", "SOL-USD", "BNB-USD", "XRP-USD", "DOGE-USD"];
const MARKET_BENCHMARKS = [
  ["^NSEI", "NIFTY 50"],
  ["^BSESN", "SENSEX"],
  ["^NSEBANK", "BANK NIFTY"],
  ["^GSPC", "S&P 500"],
  ["^IXIC", "NASDAQ"],
  ["^DJI", "DOW JONES"],
  ["AAPL", "APPLE"],
  ["NVDA", "NVIDIA"],
  ["RELIANCE.NS", "RELIANCE"],
  ["TCS.NS", "TCS"],
  ["BTC-USD", "BITCOIN"],
  ["ETH-USD", "ETHEREUM"],
];

const state = {
  page: "command",
  symbol: "AAPL",
  interval: "1d",
  token: localStorage.getItem("pt_token") || "",
  username: localStorage.getItem("pt_user") || "",
  autoEval: localStorage.getItem("pt_autoeval") !== "0",
  authMode: "login",
  quote: null,
  historyData: null,
  signalsData: null,
  smcData: null,
  aiData: null,
  analytics: null,
  pendingOrders: [],
  watchlist: [],
  tradesPage: [],
  tradesNextBefore: null,
  overlays: { ema20: true, ema50: true, bb: false, vwap: false, sr: true, orders: true },
  ticket: {
    side: "BUY",
    orderType: "MARKET",
    qty: "1",
    triggerPrice: "",
    slPrice: "",
    tpPrice: "",
    riskPct: "1.0",
    useRiskSizer: false,
    strategy: "MANUAL",
    note: "",
    idemKey: newIdemKey(),
    busy: false,
  },
};

function newIdemKey() {
  if (crypto && crypto.randomUUID) return crypto.randomUUID();
  return "pt-" + Date.now() + "-" + Math.random().toString(16).slice(2);
}

const $ = (id) => document.getElementById(id);
function esc(v) {
  return String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function fmtUsd(v, digits = 2) {
  const n = Number(v);
  if (!Number.isFinite(n)) return "—";
  const sign = n < 0 ? "-" : "";
  return sign + "$" + Math.abs(n).toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits });
}
function fmtNum(v, digits = 2) {
  const n = Number(v);
  if (!Number.isFinite(n)) return "—";
  return n.toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits });
}
function fmtNative(v, cur = "USD") {
  const n = Number(v);
  if (!Number.isFinite(n)) return "—";
  const sym = cur === "INR" ? "₹" : cur === "USD" ? "$" : cur + " ";
  return sym + n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function toast(msg, kind = "ok") {
  const box = $("toasts");
  const el = document.createElement("div");
  el.className = "toast " + kind;
  el.setAttribute("role", kind === "err" ? "alert" : "status");
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => el.remove(), 4800);
}

async function api(path, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  if (opts.auth && state.token) {
    headers["Authorization"] = "Bearer " + state.token;
  }
  if (opts.json !== undefined) {
    headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(opts.json);
    delete opts.json;
  }
  const r = await fetch(path, { ...opts, headers });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) {
    const msg = (j.error && j.error.message) || j.detail || ("HTTP " + r.status);
    const err = new Error(msg);
    err.status = r.status;
    err.code = j.error && j.error.code;
    throw err;
  }
  return j;
}

/* ---------- Neural Particle Canvas ---------- */
(function initParticles() {
  const fx = $("fx"), g = fx.getContext("2d");
  let P = [];
  function sz() {
    fx.width = innerWidth;
    fx.height = innerHeight;
    P = Array.from({ length: Math.min(65, (innerWidth / 20) | 0) }, () => ({
      x: Math.random() * fx.width,
      y: Math.random() * fx.height,
      vx: (Math.random() - 0.5) * 0.24,
      vy: (Math.random() - 0.5) * 0.24,
    }));
  }
  sz();
  addEventListener("resize", sz);
  (function loop() {
    g.clearRect(0, 0, fx.width, fx.height);
    P.forEach((p, i) => {
      p.x = (p.x + p.vx + fx.width) % fx.width;
      p.y = (p.y + p.vy + fx.height) % fx.height;
      g.fillStyle = "rgba(34,228,255,.65)";
      g.fillRect(p.x, p.y, 1.5, 1.5);
      for (let j = i + 1; j < P.length; j++) {
        const d = Math.hypot(p.x - P[j].x, p.y - P[j].y);
        if (d < 115) {
          g.strokeStyle = `rgba(120,190,255,${0.11 * (1 - d / 115)})`;
          g.beginPath();
          g.moveTo(p.x, p.y);
          g.lineTo(P[j].x, P[j].y);
          g.stroke();
        }
      }
    });
    if (!matchMedia("(prefers-reduced-motion: reduce)").matches) requestAnimationFrame(loop);
  })();
})();

/* ---------- Navigation ---------- */
function buildNav() {
  const wrap = $("navItems");
  wrap.innerHTML = "";
  PAGES.forEach((p) => {
    const b = document.createElement("button");
    b.dataset.page = p.id;
    b.className = state.page === p.id ? "on" : "";
    b.innerHTML = `<span>${esc(p.label)}</span>` + (p.badgeId ? `<span class="nav-badge" id="${p.badgeId}">0</span>` : "");
    b.onclick = () => switchPage(p.id);
    wrap.appendChild(b);
  });
}

function switchPage(pageId) {
  state.page = pageId;
  document.querySelectorAll("#navItems button").forEach((b) => b.classList.toggle("on", b.dataset.page === pageId));
  document.querySelectorAll(".page-sec").forEach((s) => s.classList.toggle("active", s.id === "page-" + pageId));

  if (pageId === "crypto" && !/-USD(T)?$/i.test(state.symbol)) {
    setSymbol("BTC-USD", false);
  }
  if (pageId === "markets") loadGlobalMarkets();
  if (pageId === "scanner" && !$("scanOut").innerHTML) runScanner();
  if (pageId === "stock") loadStockProfile();
  if (pageId === "crypto") loadCryptoGrid();
  if (pageId === "tech") loadTechnicals();
  if (pageId === "smc") loadSmc();
  if (pageId === "watchlist") loadWatchlistView();
  if (pageId === "paper") refreshAccountState();
  if (pageId === "portfolio") refreshPortfolioPage();
  if (pageId === "backtest" && !$("btKpis").innerHTML) runBacktest();
  if (pageId === "settings") renderSettings();
  if (pageId === "command" && mainChart) {
    setTimeout(() => mainChart.resize($("chart").clientWidth, 440), 20);
  }
}

/* ---------- Timeframes & Search ---------- */
function buildTimeframes() {
  const tfWrap = $("tf");
  [["15m", "15m"], ["1h", "1H"], ["1d", "1D"], ["1wk", "1W"], ["1mo", "1M"]].forEach(([k, l]) => {
    const b = document.createElement("button");
    b.textContent = l;
    b.dataset.tf = k;
    if (k === state.interval) b.className = "on";
    b.onclick = () => {
      state.interval = k;
      [...tfWrap.children].forEach((x) => x.classList.toggle("on", x.dataset.tf === k));
      loadSymbolData();
    };
    tfWrap.appendChild(b);
  });
}

let searchTimer = null;
function initSearch() {
  const inp = $("sym");
  const dd = $("searchDd");
  function renderSearchResults(items) {
    if (!items.length) {
      dd.classList.remove("open");
      return;
    }
    dd.innerHTML = items
      .map((m) => `<div class="search-item" data-sym="${esc(m.symbol)}"><span><b>${esc(m.symbol)}</b> · ${esc(m.name)}</span><span class="meta">${esc(m.market)}</span></div>`)
      .join("");
    dd.classList.add("open");
    dd.querySelectorAll(".search-item").forEach((el) => {
      el.onclick = () => {
        dd.classList.remove("open");
        setSymbol(el.dataset.sym);
      };
    });
  }
  async function runSearch(queryOverride = null) {
    const q = queryOverride !== null ? queryOverride : inp.value.trim();
    const mkt = $("mktFilter").value;
    try {
      const d = await api(`/api/search?q=${encodeURIComponent(q)}&market=${encodeURIComponent(mkt)}&limit=15`);
      renderSearchResults(d.items);
    } catch {
      dd.classList.remove("open");
    }
  }
  inp.addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => runSearch(), 220);
  });
  inp.addEventListener("focus", () => runSearch());
  $("mktFilter").addEventListener("change", () => runSearch(""));
  inp.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      dd.classList.remove("open");
      setSymbol(inp.value.trim().toUpperCase());
    }
  });
  document.addEventListener("click", (e) => {
    if (!e.target.closest(".search-wrap") && e.target !== $("mktFilter")) dd.classList.remove("open");
  });
}

function setSymbol(sym, reload = true) {
  if (!sym) return;
  state.symbol = sym.trim().toUpperCase();
  $("sym").value = state.symbol;
  state.aiData = null;
  state.smcData = null;
  state.signalsData = null;
  state.ticket.triggerPrice = "";
  state.ticket.slPrice = "";
  state.ticket.tpPrice = "";
  state.ticket.idemKey = newIdemKey();
  $("cmdApplyAiBtn").style.display = "none";
  $("cmdAiBox").innerHTML = 'Click <b>Run AI Forecast</b> to train 5 chronological models + ensemble on the loaded history.';
  updateWatchBtn();
  if (reload) loadSymbolData();
}

/* ---------- Lightweight Charts ---------- */
let mainChart = null, candleSer = null, volSer = null, ema20Ser = null, ema50Ser = null, bbUpSer = null, bbLowSer = null, vwapSer = null;
let priceLines = [];
let eqChart = null, eqSer = null;
let btChart = null, btSer = null;

function ensureMainChart() {
  if (mainChart) return;
  const box = $("chart");
  mainChart = LightweightCharts.createChart(box, {
    autoSize: true,
    layout: { background: { color: "transparent" }, textColor: "#8296ba" },
    grid: { vertLines: { color: "rgba(120,190,255,.07)" }, horzLines: { color: "rgba(120,190,255,.07)" } },
    crosshair: { mode: 0 },
    timeScale: { borderColor: "rgba(120,190,255,.2)", timeVisible: true },
    rightPriceScale: { borderColor: "rgba(120,190,255,.2)" },
  });
  candleSer = mainChart.addCandlestickSeries({
    upColor: "#3dff9a",
    downColor: "#ff5c7a",
    borderVisible: false,
    wickUpColor: "#3dff9a",
    wickDownColor: "#ff5c7a",
  });
  volSer = mainChart.addHistogramSeries({
    priceFormat: { type: "volume" },
    priceScaleId: "vol",
    color: "rgba(155,107,255,.32)",
  });
  mainChart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
  ema20Ser = mainChart.addLineSeries({ color: "#22e4ff", lineWidth: 1.5, title: "EMA20" });
  ema50Ser = mainChart.addLineSeries({ color: "#9b6bff", lineWidth: 1.5, title: "EMA50" });
  bbUpSer = mainChart.addLineSeries({ color: "rgba(255,200,87,.55)", lineWidth: 1, lineStyle: 2, title: "BB+" });
  bbLowSer = mainChart.addLineSeries({ color: "rgba(255,200,87,.55)", lineWidth: 1, lineStyle: 2, title: "BB-" });
  vwapSer = mainChart.addLineSeries({ color: "#3dff9a", lineWidth: 1.5, lineStyle: 1, title: "VWAP" });
}

function redrawChartOverlays() {
  if (!candleSer || !state.historyData) return;
  const d = state.historyData;
  const ov = state.overlays;
  ema20Ser.setData(ov.ema20 ? d.overlays.ema20 : []);
  ema50Ser.setData(ov.ema50 ? d.overlays.ema50 : []);
  bbUpSer.setData(ov.bb ? d.overlays.bb_upper : []);
  bbLowSer.setData(ov.bb ? d.overlays.bb_lower : []);
  vwapSer.setData(ov.vwap ? d.overlays.vwap : []);

  priceLines.forEach((pl) => {
    try { candleSer.removePriceLine(pl); } catch {}
  });
  priceLines = [];

  if (ov.sr) {
    if (d.resistance) {
      priceLines.push(candleSer.createPriceLine({
        price: d.resistance, color: "rgba(255,92,122,0.7)", lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: "RES",
      }));
    }
    if (d.support) {
      priceLines.push(candleSer.createPriceLine({
        price: d.support, color: "rgba(61,255,154,0.7)", lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: "SUP",
      }));
    }
  }
  if (ov.orders && state.pendingOrders.length) {
    const fx = (state.quote && state.quote.fx_rate) || 1.0;
    state.pendingOrders
      .filter((o) => o.status === "OPEN" && o.symbol === state.symbol)
      .forEach((o) => {
        const nativeTrig = Number(o.trigger_price_usd) / fx;
        const col = o.order_type === "STOP_LOSS" ? "#ff5c7a" : o.order_type === "TAKE_PROFIT" ? "#3dff9a" : "#22e4ff";
        priceLines.push(candleSer.createPriceLine({
          price: nativeTrig,
          color: col,
          lineWidth: 2,
          lineStyle: 1,
          axisLabelVisible: true,
          title: `${o.order_type} ${o.side}`,
        }));
      });
  }
}

/* ---------- Load Active Symbol Data ---------- */
async function loadSymbolData() {
  const sym = state.symbol;
  $("status").textContent = `Fetching ${sym} (${state.interval})...`;
  $("status").className = "meta";
  ensureMainChart();
  try {
    const [hist, sig] = await Promise.all([
      api(`/api/history?symbol=${encodeURIComponent(sym)}&interval=${encodeURIComponent(state.interval)}`),
      api(`/api/signals?symbol=${encodeURIComponent(sym)}&interval=${encodeURIComponent(state.interval)}`).catch(() => null),
    ]);
    state.historyData = hist;
    state.signalsData = sig;
    state.quote = hist.quote;

    candleSer.setData(hist.candles);
    volSer.setData(
      hist.candles.map((c) => ({
        time: c.time,
        value: c.volume,
        color: c.close >= c.open ? "rgba(61,255,154,.28)" : "rgba(255,92,122,.28)",
      }))
    );
    redrawChartOverlays();
    mainChart.timeScale().fitContent();

    const q = hist.quote;
    const ch = q.change_pct || 0;
    $("cmdTitle").innerHTML = `${esc(sym)} <span class="${ch >= 0 ? "up" : "down"}" style="font-size:17px">${fmtNative(q.price, q.currency)} (${ch >= 0 ? "+" : ""}${ch.toFixed(2)}%)</span>`;
    $("cmdSub").textContent = q.currency !== "USD" && q.price_usd ? `USD Execution Price: ${fmtUsd(q.price_usd)} · ${hist.rows.toLocaleString()} candles` : `${hist.rows.toLocaleString()} candles`;
    $("status").textContent = `Live · updated ${new Date(hist.fetched_at * 1000).toLocaleTimeString()}`;
    $("src").innerHTML = `Source: ${esc(hist.source)}${hist.stale ? ' <span class="warn">Stale cache (refresh failed).</span>' : ""}`;

    const trendCls = sig && sig.trend && sig.trend.includes("Bull") ? "up" : sig && sig.trend && sig.trend.includes("Bear") ? "down" : "cyan";
    $("cmdMetrics").innerHTML = `
      <div class="card"><h4>USD Execution Price</h4><div class="v">${fmtUsd(q.price_usd)}</div><p>Native: ${esc(fmtNative(q.price, q.currency))}</p></div>
      <div class="card"><h4>Trend Alignment</h4><div class="v ${trendCls}">${esc(sig ? sig.trend : "—")}</div><p>Signal Score: ${sig ? sig.score : 0}</p></div>
      <div class="card"><h4>RSI (14) / ATR</h4><div class="v">${sig ? sig.rsi.toFixed(1) : "—"}</div><p>ATR: ${sig ? fmtNum(sig.atr, 2) : "—"} · Vol: ${sig ? sig.volatility.toFixed(1) + "%" : "—"}</p></div>
      <div class="card"><h4>Key S / R Levels</h4><div class="v">${fmtNum(hist.support, 2)} / ${fmtNum(hist.resistance, 2)}</div><p>30-bar swing range</p></div>
    `;

    renderAllTickets();
    if (state.page === "stock") loadStockProfile();
    if (state.page === "tech") renderTechnicals(sig);
    if (state.page === "smc") loadSmc();
  } catch (e) {
    candleSer.setData([]);
    volSer.setData([]);
    $("status").textContent = "Data error: " + e.message;
    $("status").className = "meta warn";
    toast(`Price feed offline for ${sym}. No order placed. Retry in a few seconds.`, "err");
  }
}

/* ---------- Global Ticker Strip ---------- */
async function loadTicker() {
  try {
    const d = await api("/api/ticker");
    $("tick").innerHTML = d.items
      .map((it) => {
        if (!it.ok) return `<div class="tk" data-sym="${esc(it.symbol)}"><b>${esc(it.label)}</b><div class="meta warn">offline</div></div>`;
        const ch = it.change_pct || 0;
        return `<div class="tk" data-sym="${esc(it.symbol)}"><b>${esc(it.label)}</b><div class="tk-p">${esc(fmtNative(it.price, it.currency))}</div><span class="${ch >= 0 ? "up" : "down"}">${ch >= 0 ? "▲" : "▼"} ${ch.toFixed(2)}%</span></div>`;
      })
      .join("");
    $("tick").querySelectorAll(".tk").forEach((el) => {
      el.onclick = () => setSymbol(el.dataset.sym);
    });
  } catch {}
}

/* ---------- Auth & Account State ---------- */
function openAuthModal(mode = "login") {
  state.authMode = mode;
  $("tabLogin").className = mode === "login" ? "on" : "";
  $("tabReg").className = mode === "reg" ? "on" : "";
  $("authSubmitBtn").textContent = mode === "login" ? "Sign In" : "Create Account";
  $("authErr").textContent = "";
  $("authModal").classList.add("open");
}

function closeAuthModal() {
  $("authModal").classList.remove("open");
}

async function submitAuth(username, password, mode) {
  $("authErr").textContent = "";
  try {
    if (mode === "reg") {
      await api("/auth/register", { method: "POST", json: { username, password } });
    }
    const res = await api("/auth/login", { method: "POST", json: { username, password } });
    state.token = res.token;
    state.username = username;
    localStorage.setItem("pt_token", state.token);
    localStorage.setItem("pt_user", state.username);
    closeAuthModal();
    toast(`Connected as ${username}`, "ok");
    await refreshAccountState();
  } catch (e) {
    $("authErr").textContent = e.message;
  }
}

async function launchDemoAccount() {
  const demoUser = "demo_trader", demoPass = "QuantumDemo2026";
  $("authErr").textContent = "Connecting demo account...";
  try {
    const res = await api("/auth/login", { method: "POST", json: { username: demoUser, password: demoPass } });
    state.token = res.token;
    state.username = demoUser;
    localStorage.setItem("pt_token", state.token);
    localStorage.setItem("pt_user", state.username);
    closeAuthModal();
    toast(`Connected as ${demoUser}`, "ok");
    await refreshAccountState();
  } catch (e) {
    if (e.code === "bad_credentials" || e.status === 401) {
      await submitAuth(demoUser, demoPass, "reg");
    } else {
      $("authErr").textContent = e.message;
    }
  }
}

function signOut() {
  if (state.token) {
    api("/auth/logout", { method: "POST", auth: true }).catch(() => {});
  }
  state.token = "";
  state.username = "";
  state.analytics = null;
  state.pendingOrders = [];
  state.watchlist = [];
  localStorage.removeItem("pt_token");
  localStorage.removeItem("pt_user");
  updateHud();
  renderAllTickets();
  renderSettings();
  toast("Signed out of paper trading account.");
}

async function refreshAccountState() {
  if (!state.token) {
    updateHud();
    renderAllTickets();
    return;
  }
  try {
    const [an, po, wl, tr] = await Promise.all([
      api("/analytics", { auth: true }),
      api("/orders/pending", { auth: true }),
      api("/watchlist", { auth: true }),
      api("/trades?limit=25", { auth: true }),
    ]);
    state.analytics = an;
    state.pendingOrders = po.orders || [];
    state.watchlist = wl.symbols || [];
    state.tradesPage = tr.trades || [];
    state.tradesNextBefore = tr.next_before_id;
    updateHud();
    updateWatchBtn();
    redrawChartOverlays();
    renderAllTickets();
    renderCommandOrdersBox();
    if (state.page === "paper") renderPaperDesk();
    if (state.page === "portfolio") renderPortfolioPage();
    if (state.page === "watchlist") loadWatchlistView();
    if (state.page === "settings") renderSettings();
  } catch (e) {
    if (e.status === 401) {
      signOut();
    }
  }
}

function updateHud() {
  const authed = Boolean(state.token && state.analytics);
  $("navUser").textContent = authed ? `@${state.username}` : "Guest Mode";
  $("authBtn").textContent = authed ? `@${state.username}` : "Sign In / Demo";
  if (!authed) {
    $("hudEquity").textContent = "$100,000.00";
    $("hudCash").textContent = "$100,000.00";
    $("hudUpnl").textContent = "$0.00";
    $("hudUpnl").className = "";
    $("hudRpnl").textContent = "$0.00";
    $("hudRpnl").className = "";
    $("hudAudit").textContent = "Sign in";
    $("hudAudit").className = "meta";
    $("openCount").textContent = "0";
    const nb = $("navOpenBadge");
    if (nb) nb.textContent = "0";
    return;
  }
  const p = state.analytics.portfolio;
  const upnl = Number(state.analytics.unrealized_pnl_usd);
  const rpnl = Number(p.realized_pnl_usd);
  const openCnt = state.pendingOrders.filter((o) => o.status === "OPEN").length;

  $("hudEquity").textContent = fmtUsd(p.equity_usd);
  $("hudCash").textContent = fmtUsd(p.cash_usd);
  $("hudUpnl").textContent = fmtUsd(upnl);
  $("hudUpnl").className = upnl >= 0 ? "up" : "down";
  $("hudRpnl").textContent = fmtUsd(rpnl);
  $("hudRpnl").className = rpnl >= 0 ? "up" : "down";
  const ok = state.analytics.reconcile && state.analytics.reconcile.ok;
  $("hudAudit").textContent = ok ? "VERIFIED ✓" : "MISMATCH!";
  $("hudAudit").className = ok ? "up" : "down";
  $("openCount").textContent = String(openCnt);
  const nb = $("navOpenBadge");
  if (nb) nb.textContent = String(openCnt);
}

/* ---------- Pro Order Ticket (shared across Command Center & Paper Desk) ---------- */
function currentPositionFor(sym) {
  if (!state.analytics) return null;
  return (state.analytics.portfolio.positions || []).find((p) => p.symbol === sym) || null;
}

function buildTicketHtml(prefix) {
  const t = state.ticket;
  const q = state.quote;
  const priceUsd = q && q.price_usd ? Number(q.price_usd) : NaN;
  const pos = currentPositionFor(state.symbol);
  const heldQty = pos ? Number(pos.qty) : 0;
  const cash = state.analytics ? Number(state.analytics.portfolio.cash_usd) : 100000;
  const equity = state.analytics ? Number(state.analytics.portfolio.equity_usd) : 100000;
  const authed = Boolean(state.token);

  const isMarket = t.orderType === "MARKET";
  const isBuy = t.side === "BUY";
  const execPrice = isMarket ? priceUsd : Number(t.triggerPrice || priceUsd);
  const qtyNum = Number(t.qty || 0);
  const estTotal = Number.isFinite(execPrice) && qtyNum > 0 ? execPrice * qtyNum : NaN;
  const slNum = Number(t.slPrice || 0);
  const tpNum = Number(t.tpPrice || 0);
  const rr = isBuy && isMarket && slNum > 0 && tpNum > 0 && Number.isFinite(priceUsd) && priceUsd > slNum
    ? (tpNum - priceUsd) / (priceUsd - slNum)
    : null;

  const sideBtns = t.orderType === "STOP_LOSS" || t.orderType === "TAKE_PROFIT"
    ? `<button data-side="SELL" class="sell-on">SELL (Protective Exit)</button>`
    : `<button data-side="BUY" class="${isBuy ? "buy-on" : ""}">BUY</button>
       <button data-side="SELL" class="${!isBuy ? "sell-on" : ""}">SELL</button>`;

  return `
  <div class="ticket" id="${prefix}-wrap">
    <div class="seg" data-role="otype">
      <button data-ot="MARKET" class="${t.orderType === "MARKET" ? "on" : ""}">MARKET</button>
      <button data-ot="LIMIT" class="${t.orderType === "LIMIT" ? "on" : ""}">LIMIT</button>
      <button data-ot="STOP_LOSS" class="${t.orderType === "STOP_LOSS" ? "on" : ""}">STOP LOSS</button>
      <button data-ot="TAKE_PROFIT" class="${t.orderType === "TAKE_PROFIT" ? "on" : ""}">TAKE PROFIT</button>
    </div>

    <div class="seg" data-role="oside">${sideBtns}</div>

    <div class="ticket-summary">
      <div class="row"><span class="meta">Execution Asset</span><b>${esc(state.symbol)} @ ${Number.isFinite(priceUsd) ? fmtUsd(priceUsd) : "—"}</b></div>
      <div class="row"><span class="meta">Position Held</span><span>${pos ? `${fmtNum(heldQty, 4)} @ ${fmtUsd(pos.avg_cost_usd)}` : "0.0000"}</span></div>
      ${pos ? `<div class="row"><span class="meta">Position P&amp;L</span><span class="${Number(pos.unrealized_pnl_usd) >= 0 ? "up" : "down"}">${fmtUsd(pos.unrealized_pnl_usd)} (${pos.return_pct}%)</span></div>` : ""}
    </div>

    ${!isMarket ? `
      <div class="field">
        <label>Trigger Price (USD) <span>Live: ${Number.isFinite(priceUsd) ? fmtUsd(priceUsd) : "—"}</span></label>
        <input data-field="triggerPrice" type="number" step="0.01" min="0.0001" value="${esc(t.triggerPrice || (Number.isFinite(priceUsd) ? priceUsd.toFixed(2) : ""))}" placeholder="USD trigger price">
      </div>
    ` : ""}

    <div class="field">
      <label>Quantity <span class="cyan" style="cursor:pointer" data-action="toggleRisk">${t.useRiskSizer ? "✓ Risk Sizer ON" : "⚡ Risk Sizer"}</span></label>
      <input data-field="qty" type="number" step="0.0001" min="0.000001" value="${esc(t.qty)}">
    </div>

    <div class="quick-pcts">
      <button class="btn" data-pct="0.25">25%</button>
      <button class="btn" data-pct="0.5">50%</button>
      <button class="btn" data-pct="0.75">75%</button>
      <button class="btn" data-pct="1">MAX</button>
    </div>

    ${t.useRiskSizer && isBuy ? `
      <div class="card" style="padding:10px">
        <div class="field-row">
          <div class="field">
            <label>Risk % of Equity (${fmtUsd(equity * Number(t.riskPct || 1) / 100)})</label>
            <input data-field="riskPct" type="number" step="0.25" min="0.1" max="25" value="${esc(t.riskPct)}">
          </div>
          <div class="field">
            <label>Calculate Qty</label>
            <button class="btn" data-action="calcRisk" style="height:38px">Apply Size</button>
          </div>
        </div>
        <div class="meta" style="margin-top:6px">Uses your Stop-Loss price below to size the position accurately.</div>
      </div>
    ` : ""}

    ${isMarket && isBuy ? `
      <div class="field-row">
        <div class="field">
          <label>Bracket Stop Loss ($)</label>
          <input data-field="slPrice" type="number" step="0.01" value="${esc(t.slPrice)}" placeholder="Optional SL">
        </div>
        <div class="field">
          <label>Bracket Take Profit ($)</label>
          <input data-field="tpPrice" type="number" step="0.01" value="${esc(t.tpPrice)}" placeholder="Optional TP">
        </div>
      </div>
    ` : ""}

    <div class="field-row">
      <div class="field">
        <label>Strategy Tag</label>
        <select data-field="strategy">
          ${["MANUAL", "AI_CONSENSUS", "SMC_ZONE", "BREAKOUT", "MEAN_REVERT"].map((s) => `<option value="${s}" ${t.strategy === s ? "selected" : ""}>${s}</option>`).join("")}
        </select>
      </div>
      <div class="field">
        <label>Trade Note</label>
        <input data-field="note" maxlength="240" value="${esc(t.note)}" placeholder="Setup thesis...">
      </div>
    </div>

    <div class="ticket-summary">
      <div class="row"><span class="meta">Est. Order Total</span><b>${Number.isFinite(estTotal) ? fmtUsd(estTotal) : "—"}</b></div>
      <div class="row"><span class="meta">Available Cash</span><span>${fmtUsd(cash)}</span></div>
      ${rr !== null ? `<div class="row"><span class="meta">Risk : Reward</span><b class="${rr >= 1.5 ? "up" : "warn"}">1 : ${rr.toFixed(2)}</b></div>` : ""}
    </div>

    ${authed
      ? `<button class="btn ${isBuy ? "btn-buy" : "btn-sell"}" data-action="submitOrder" ${t.busy ? "disabled" : ""}>
           ${t.busy ? "Executing..." : `${isMarket ? "Execute" : "Place " + t.orderType.replace("_", " ")} ${t.side} ${esc(state.symbol)}`}
         </button>`
      : `<button class="go" data-action="openAuth">Sign In / Demo to Trade</button>`
    }
  </div>`;
}

function bindTicketEvents(container) {
  const wrap = container.firstElementChild;
  if (!wrap) return;
  wrap.querySelectorAll("[data-ot]").forEach((b) => {
    b.onclick = () => {
      state.ticket.orderType = b.dataset.ot;
      if (b.dataset.ot === "STOP_LOSS" || b.dataset.ot === "TAKE_PROFIT") {
        state.ticket.side = "SELL";
      }
      if (!state.ticket.triggerPrice && state.quote && state.quote.price_usd) {
        const p = Number(state.quote.price_usd);
        const mult = b.dataset.ot === "STOP_LOSS" ? 0.97 : b.dataset.ot === "TAKE_PROFIT" ? 1.06 : 1.0;
        state.ticket.triggerPrice = (p * mult).toFixed(2);
      }
      state.ticket.idemKey = newIdemKey();
      renderAllTickets();
    };
  });
  wrap.querySelectorAll("[data-side]").forEach((b) => {
    b.onclick = () => {
      state.ticket.side = b.dataset.side;
      state.ticket.idemKey = newIdemKey();
      renderAllTickets();
    };
  });
  wrap.querySelectorAll("[data-field]").forEach((inp) => {
    const evt = inp.tagName === "SELECT" ? "change" : "input";
    inp.addEventListener(evt, () => {
      state.ticket[inp.dataset.field] = inp.value;
      if (["qty", "slPrice", "tpPrice"].includes(inp.dataset.field)) {
        state.ticket.idemKey = newIdemKey();
      }
      // Update summary live without losing focus by refreshing sibling ticket only on blur/change
      const estEl = wrap.querySelector(".ticket-summary:last-of-type .row b");
      const p = state.quote && state.quote.price_usd ? Number(state.quote.price_usd) : NaN;
      const execP = state.ticket.orderType === "MARKET" ? p : Number(state.ticket.triggerPrice || p);
      const qn = Number(state.ticket.qty || 0);
      if (estEl) estEl.textContent = Number.isFinite(execP) && qn > 0 ? fmtUsd(execP * qn) : "—";
    });
  });
  wrap.querySelectorAll("[data-pct]").forEach((b) => {
    b.onclick = () => {
      const pct = Number(b.dataset.pct);
      const p = state.quote && state.quote.price_usd ? Number(state.quote.price_usd) : NaN;
      const execP = state.ticket.orderType === "MARKET" ? p : Number(state.ticket.triggerPrice || p);
      if (state.ticket.side === "BUY") {
        const cash = state.analytics ? Number(state.analytics.portfolio.cash_usd) : 100000;
        if (Number.isFinite(execP) && execP > 0) {
          const maxQ = Math.floor(((cash * pct) / execP) * 10000) / 10000;
          state.ticket.qty = String(Math.max(0.0001, maxQ));
        }
      } else {
        const pos = currentPositionFor(state.symbol);
        const held = pos ? Number(pos.qty) : 0;
        const sellQ = Math.floor(held * pct * 10000) / 10000;
        state.ticket.qty = String(Math.max(0.0001, sellQ));
      }
      state.ticket.idemKey = newIdemKey();
      renderAllTickets();
    };
  });
  const toggleRisk = wrap.querySelector("[data-action='toggleRisk']");
  if (toggleRisk) {
    toggleRisk.onclick = () => {
      state.ticket.useRiskSizer = !state.ticket.useRiskSizer;
      if (state.ticket.useRiskSizer && !state.ticket.slPrice && state.quote && state.quote.price_usd) {
        state.ticket.slPrice = (Number(state.quote.price_usd) * 0.96).toFixed(2);
      }
      renderAllTickets();
    };
  }
  const calcRisk = wrap.querySelector("[data-action='calcRisk']");
  if (calcRisk) {
    calcRisk.onclick = () => {
      const p = state.quote && state.quote.price_usd ? Number(state.quote.price_usd) : NaN;
      const entry = state.ticket.orderType === "MARKET" ? p : Number(state.ticket.triggerPrice || p);
      const sl = Number(state.ticket.slPrice);
      const riskPct = Number(state.ticket.riskPct || 1);
      const eq = state.analytics ? Number(state.analytics.portfolio.equity_usd) : 100000;
      const cash = state.analytics ? Number(state.analytics.portfolio.cash_usd) : 100000;
      if (!Number.isFinite(entry) || !Number.isFinite(sl) || sl <= 0 || sl >= entry) {
        toast("Enter a valid Stop-Loss below entry price to size by risk.", "err");
        return;
      }
      const riskUsd = eq * (riskPct / 100);
      let q = riskUsd / (entry - sl);
      const maxCashQ = cash / entry;
      if (q > maxCashQ) {
        q = maxCashQ;
        toast("Position capped by available cash.", "ok");
      }
      state.ticket.qty = String(Math.max(0.0001, Math.floor(q * 10000) / 10000));
      state.ticket.idemKey = newIdemKey();
      renderAllTickets();
    };
  }
  const openAuth = wrap.querySelector("[data-action='openAuth']");
  if (openAuth) openAuth.onclick = () => openAuthModal("login");
  const subBtn = wrap.querySelector("[data-action='submitOrder']");
  if (subBtn) subBtn.onclick = submitOrderTicket;
}

function renderAllTickets() {
  ["ticket-cmd", "ticket-paper"].forEach((id) => {
    const el = $(id);
    if (el) {
      el.innerHTML = buildTicketHtml(id);
      bindTicketEvents(el);
    }
  });
}

async function submitOrderTicket() {
  if (!state.token) {
    openAuthModal("login");
    return;
  }
  const t = state.ticket;
  const qty = Number(t.qty);
  if (!Number.isFinite(qty) || qty <= 0) {
    toast("Quantity must be greater than zero.", "err");
    return;
  }
  t.busy = true;
  renderAllTickets();
  try {
    if (t.orderType === "MARKET") {
      const payload = {
        symbol: state.symbol,
        side: t.side,
        qty: String(qty),
        strategy: t.strategy || "MANUAL",
        note: t.note || "",
      };
      if (t.side === "BUY") {
        if (t.slPrice && Number(t.slPrice) > 0) payload.stop_loss_usd = String(t.slPrice);
        if (t.tpPrice && Number(t.tpPrice) > 0) payload.take_profit_usd = String(t.tpPrice);
      }
      const res = await api("/orders", {
        method: "POST",
        auth: true,
        headers: { "Idempotency-Key": t.idemKey },
        json: payload,
      });
      t.idemKey = newIdemKey();
      const bCount = (res.bracket_orders || []).length;
      toast(
        `${res.side} ${Number(res.qty).toFixed(4)} ${res.symbol} @ ${fmtUsd(res.price_usd)} filled.` +
          (bCount ? ` (+${bCount} bracket orders)` : ""),
        "ok"
      );
    } else {
      const trig = Number(t.triggerPrice);
      if (!Number.isFinite(trig) || trig <= 0) throw new Error("Enter a valid USD trigger price.");
      const po = await api("/orders/pending", {
        method: "POST",
        auth: true,
        json: {
          symbol: state.symbol,
          side: t.side,
          order_type: t.orderType,
          qty: String(qty),
          trigger_price_usd: String(trig),
          strategy: t.strategy || "MANUAL",
          note: t.note || "",
        },
      });
      const orderLabel = po.order_type === "STOP_LOSS"
        ? `STOP-LOSS armed: ${po.side.toLowerCase()} ${Number(po.qty).toFixed(4)} ${po.symbol} if price ≤ ${fmtUsd(po.trigger_price_usd)}`
        : `${po.order_type.replace("_", "-")} armed: ${po.side.toLowerCase()} ${Number(po.qty).toFixed(4)} ${po.symbol} @ ${fmtUsd(po.trigger_price_usd)}`;
      toast(orderLabel, "ok");
    }
    await refreshAccountState();
  } catch (e) {
    const msg = e.code === "market_unavailable"
      ? `Price feed offline for ${state.symbol}. No order placed. Retry in a few seconds.`
      : "Order rejected: " + e.message;
    toast(msg, "err");
  } finally {
    t.busy = false;
    renderAllTickets();
  }
}

/* ---------- Auto-Fill AI / ATR Levels ---------- */
async function autoFillAiLevels() {
  if (state.aiData && state.aiData.trade_signal) {
    const s = state.aiData.trade_signal;
    state.ticket.slPrice = String(s.suggested_sl_usd);
    state.ticket.tpPrice = String(s.suggested_tp_usd);
    state.ticket.strategy = "AI_CONSENSUS";
    state.ticket.idemKey = newIdemKey();
    renderAllTickets();
    toast(`Loaded AI levels: SL ${fmtUsd(s.suggested_sl_usd)} · TP ${fmtUsd(s.suggested_tp_usd)}`, "ok");
    return;
  }
  if (state.signalsData) {
    const sig = state.signalsData;
    const p = state.quote && state.quote.price_usd ? Number(state.quote.price_usd) : NaN;
    const fx = (state.quote && state.quote.fx_rate) || 1.0;
    const atrUsd = (sig.atr || 0) * fx;
    if (Number.isFinite(p) && p > 0) {
      const sl = Math.max(0.01, p - Math.max(1.5 * atrUsd, p * 0.025));
      const tp = p + Math.max(2.5 * atrUsd, p * 0.05);
      state.ticket.slPrice = sl.toFixed(2);
      state.ticket.tpPrice = tp.toFixed(2);
      state.ticket.strategy = "BREAKOUT";
      state.ticket.idemKey = newIdemKey();
      renderAllTickets();
      toast(`Loaded ATR risk levels: SL ${fmtUsd(sl)} · TP ${fmtUsd(tp)}`, "ok");
    }
  }
}

/* ---------- AI Predictions ---------- */
function renderAiResult(d, container) {
  const best = d.models.reduce((a, b) => (b.direction_accuracy > a.direction_accuracy ? b : a)).name;
  const single = d.models.filter((m) => !m.name.startsWith("Ensemble"));
  const up = single.filter((m) => m.change_pct > 0).length;
  const n = single.length;
  const frac = up / Math.max(1, n);
  const col = frac >= 0.5 ? "#3dff9a" : "#ff5c7a";
  const C = 2 * Math.PI * 44;
  const label = up === n ? "Models strongly lean UP" : up === 0 ? "Models strongly lean DOWN" : up > n / 2 ? "Models lean UP" : up < n / 2 ? "Models lean DOWN" : "Models are split";

  const verdict = `
    <div class="verdict">
      <svg class="ring" viewBox="0 0 108 108">
        <circle cx="54" cy="54" r="44" fill="none" stroke="rgba(120,190,255,.15)" stroke-width="9"/>
        <circle cx="54" cy="54" r="44" fill="none" stroke="${col}" stroke-width="9" stroke-linecap="round"
          stroke-dasharray="${C * frac} ${C}" transform="rotate(-90 54 54)" style="filter:drop-shadow(0 0 6px ${col})"/>
        <text x="54" y="61" text-anchor="middle">${up}/${n}</text>
      </svg>
      <div>
        <h3 style="color:${col};margin:0">${label}</h3>
        <div class="meta">Best on test: <b>${esc(best)}</b> · Suggested SL: ${fmtUsd(d.trade_signal.suggested_sl_usd)} · TP: ${fmtUsd(d.trade_signal.suggested_tp_usd)}</div>
      </div>
    </div>`;

  const cards = d.models
    .map((m) => {
      const upCls = m.change_pct >= 0 ? "up" : "down";
      const arr = m.change_pct >= 0 ? "▲" : "▼";
      const usdStr = m.predicted_price_usd && d.currency !== "USD" ? ` (${fmtUsd(m.predicted_price_usd)})` : "";
      const rng = m.range_low ? `<p>Range: ${fmtNative(m.range_low, d.currency)} – ${fmtNative(m.range_high, d.currency)}</p>` : "";
      return `
        <div class="card ${m.name === best ? "best" : ""}">
          <h4>${esc(m.name)}</h4>
          <div class="v">${esc(fmtNative(m.predicted_price, d.currency))}</div>
          <div class="${upCls}">${arr} ${m.change_pct.toFixed(2)}%${esc(usdStr)}</div>
          <p>Direction accuracy: ${m.direction_accuracy.toFixed(1)}%</p>
          <p>MAE ${m.mae_pct.toFixed(2)}% · RMSE ${m.rmse_pct.toFixed(2)}%</p>
          ${rng}
        </div>`;
    })
    .join("");

  container.innerHTML =
    verdict +
    `<div class="grid">${cards}</div>` +
    `<p class="meta" style="margin-top:10px">Tested on ${d.test_rows} unseen candles · Always-up baseline: ${d.always_up_accuracy.toFixed(1)}% · ${esc(d.note)}</p>`;
}

async function runAiForecast(fromCommand = false) {
  const sym = state.symbol;
  const testPct = Number($("testPct").value || 20);
  const btn = fromCommand ? $("cmdPredBtn") : $("pred");
  const out = fromCommand ? $("cmdAiBox") : $("predout");
  btn.classList.add("busy");
  out.textContent = `Training 5 chronological models on ${sym} (${state.interval})...`;
  try {
    const d = await api(`/api/predict?symbol=${encodeURIComponent(sym)}&interval=${encodeURIComponent(state.interval)}&test_pct=${testPct}`);
    state.aiData = d;
    renderAiResult(d, $("predout"));
    renderAiResult(d, $("cmdAiBox"));
    $("cmdApplyAiBtn").style.display = "inline-block";
  } catch (e) {
    out.innerHTML = `<span class="warn">AI forecast unavailable: ${esc(e.message)}</span>`;
  } finally {
    btn.classList.remove("busy");
  }
}

/* ---------- Command Center Orders Box ---------- */
function renderCommandOrdersBox() {
  const box = $("cmdOrdersBox");
  if (!state.token || !state.analytics) {
    box.innerHTML = '<span class="meta">Sign in to view live positions and pending Limit / Stop-Loss / Take-Profit triggers.</span>';
    return;
  }
  const pos = state.analytics.portfolio.positions || [];
  const open = state.pendingOrders.filter((o) => o.status === "OPEN");
  if (!pos.length && !open.length) {
    box.innerHTML = '<span class="meta">No open positions. Pick a symbol and place your first paper trade.</span>';
    return;
  }
  let html = "";
  if (pos.length) {
    html += `<div class="table-wrap"><table><thead><tr><th>Position</th><th>Qty</th><th>Price</th><th>Unrealized P&amp;L</th><th></th></tr></thead><tbody>`;
    pos.slice(0, 5).forEach((p) => {
      const up = Number(p.unrealized_pnl_usd);
      html += `<tr>
        <td><b class="cyan" style="cursor:pointer" data-jump="${esc(p.symbol)}">${esc(p.symbol)}</b></td>
        <td>${fmtNum(p.qty, 4)}</td>
        <td>${p.price_usd ? fmtUsd(p.price_usd) : "Cost"}</td>
        <td class="${up >= 0 ? "up" : "down"}">${fmtUsd(up)} (${p.return_pct}%)</td>
        <td><button class="btn btn-danger" style="height:26px;font-size:11.5px" data-close-sym="${esc(p.symbol)}" data-close-qty="${esc(p.qty)}">Close</button></td>
      </tr>`;
    });
    html += "</tbody></table></div>";
  }
  if (open.length) {
    html += `<div class="meta" style="margin:8px 0 4px">Open Trigger Orders (${open.length})</div><div class="table-wrap"><table><tbody>`;
    open.slice(0, 5).forEach((o) => {
      html += `<tr>
        <td><span class="pill open">${esc(o.order_type)}</span> <b>${esc(o.symbol)}</b></td>
        <td>${esc(o.side)} ${fmtNum(o.qty, 4)}</td>
        <td>@ ${fmtUsd(o.trigger_price_usd)}</td>
        <td><button class="btn btn-danger" style="height:25px;font-size:11px" data-cancel-id="${o.id}">Cancel</button></td>
      </tr>`;
    });
    html += "</tbody></table></div>";
  }
  box.innerHTML = html;
  bindPositionActionButtons(box);
}

function bindPositionActionButtons(root) {
  root.querySelectorAll("[data-jump]").forEach((el) => {
    el.onclick = () => {
      setSymbol(el.dataset.jump);
      switchPage("command");
    };
  });
  root.querySelectorAll("[data-close-sym]").forEach((b) => {
    b.onclick = async () => {
      const sym = b.dataset.closeSym, qty = b.dataset.closeQty;
      try {
        await api("/orders", {
          method: "POST",
          auth: true,
          headers: { "Idempotency-Key": newIdemKey() },
          json: { symbol: sym, side: "SELL", qty: String(qty), strategy: "CLOSE_POS", note: "Quick close from desk" },
        });
        toast(`Closed ${Number(qty).toFixed(4)} ${sym}`, "ok");
        await refreshAccountState();
      } catch (e) {
        toast("Close failed: " + e.message, "err");
      }
    };
  });
  root.querySelectorAll("[data-cancel-id]").forEach((b) => {
    b.onclick = async () => {
      try {
        await api(`/orders/pending/${b.dataset.cancelId}`, { method: "DELETE", auth: true });
        toast("Pending order cancelled.");
        await refreshAccountState();
      } catch (e) {
        toast(e.message, "err");
      }
    };
  });
}

/* ---------- Evaluate Pending Orders ---------- */
async function evaluateTriggers(silent = false) {
  if (!state.token) return;
  try {
    const res = await api("/orders/pending/evaluate", { method: "POST", auth: true });
    if (res.filled && res.filled.length) {
      res.filled.forEach((f) => {
        toast(`TRIGGER FILLED: ${f.trade.side} ${Number(f.trade.qty).toFixed(4)} ${f.trade.symbol} @ ${fmtUsd(f.trade.price_usd)}`, "ok");
      });
      await refreshAccountState();
    } else if (res.rejected && res.rejected.length) {
      res.rejected.forEach((r) => toast(`Trigger #${r.id} (${r.symbol}) rejected: ${r.reject_reason}`, "err"));
      await refreshAccountState();
    } else if (!silent) {
      toast(`Checked ${res.checked} open trigger order(s); none triggered yet.`);
    }
  } catch (e) {
    if (!silent) toast("Trigger check error: " + e.message, "err");
  }
}

/* ---------- Global Markets, Scanner, Stock Profile, Crypto ---------- */
async function loadGlobalMarkets() {
  const g = $("marketsGrid");
  g.innerHTML = '<div class="meta">Loading global benchmarks...</div>';
  const cards = await Promise.all(
    MARKET_BENCHMARKS.map(async ([sym, name]) => {
      try {
        const d = await api(`/api/history?symbol=${encodeURIComponent(sym)}&interval=1d`);
        const q = d.quote, ch = q.change_pct || 0;
        return `<div class="card" style="cursor:pointer" data-jump="${esc(sym)}">
          <h4>${esc(name)} · ${esc(sym)}</h4>
          <div class="v">${esc(fmtNative(q.price, q.currency))}</div>
          <div class="${ch >= 0 ? "up" : "down"}">${ch >= 0 ? "▲" : "▼"} ${ch.toFixed(2)}%</div>
          <p>USD: ${fmtUsd(q.price_usd)}</p>
        </div>`;
      } catch {
        return `<div class="card"><h4>${esc(name)}</h4><div class="meta warn">Unavailable</div></div>`;
      }
    })
  );
  g.innerHTML = cards.join("");
  g.querySelectorAll("[data-jump]").forEach((c) => {
    c.onclick = () => {
      setSymbol(c.dataset.jump);
      switchPage("command");
    };
  });
}

async function runScanner() {
  const mkt = $("scanMarket").value;
  const out = $("scanOut");
  out.innerHTML = '<div class="meta">Scanning market indicators...</div>';
  try {
    const d = await api(`/api/scanner?market=${encodeURIComponent(mkt)}`);
    if (!d.items.length) {
      out.innerHTML = '<div class="meta warn">No scanner data returned.</div>';
      return;
    }
    out.innerHTML = `<table>
      <thead><tr><th>Symbol</th><th>Price</th><th>USD</th><th>24h %</th><th>RSI(14)</th><th>Trend</th><th>Score</th><th>Support / Res</th><th>Actions</th></tr></thead>
      <tbody>
        ${d.items
          .map((r) => {
            const ch = r.change_pct || 0;
            const rsiCls = r.rsi >= 70 ? "down" : r.rsi <= 30 ? "up" : "";
            const tCls = r.trend.includes("Bull") ? "bull" : r.trend.includes("Bear") ? "bear" : "open";
            return `<tr>
              <td><b>${esc(r.symbol)}</b></td>
              <td>${esc(fmtNative(r.price, r.currency))}</td>
              <td>${fmtUsd(r.price_usd)}</td>
              <td class="${ch >= 0 ? "up" : "down"}">${ch >= 0 ? "+" : ""}${ch.toFixed(2)}%</td>
              <td class="${rsiCls}">${r.rsi.toFixed(1)}</td>
              <td><span class="pill ${tCls}">${esc(r.trend)}</span></td>
              <td><b>${r.score > 0 ? "+" + r.score : r.score}</b></td>
              <td>${fmtNum(r.support, 2)} / ${fmtNum(r.resistance, 2)}</td>
              <td><button class="btn" data-jump="${esc(r.symbol)}">Analyze &amp; Trade</button></td>
            </tr>`;
          })
          .join("")}
      </tbody>
    </table>`;
    out.querySelectorAll("[data-jump]").forEach((b) => {
      b.onclick = () => {
        setSymbol(b.dataset.jump);
        switchPage("command");
      };
    });
  } catch (e) {
    out.innerHTML = `<div class="meta warn">Scanner error: ${esc(e.message)}</div>`;
  }
}

async function loadStockProfile() {
  $("stockTitle").textContent = `Asset Intelligence: ${state.symbol}`;
  $("profileBox").innerHTML = "Loading profile...";
  try {
    const p = await api(`/api/profile?symbol=${encodeURIComponent(state.symbol)}`);
    $("profileBox").innerHTML = `
      <div class="grid" style="margin-bottom:12px">
        <div class="card"><h4>Company / Asset</h4><div class="v" style="font-size:20px">${esc(p.name)}</div></div>
        <div class="card"><h4>Sector</h4><div class="v" style="font-size:20px">${esc(p.sector)}</div></div>
        <div class="card"><h4>Industry</h4><div class="v" style="font-size:20px">${esc(p.industry)}</div></div>
      </div>
      <p style="line-height:1.6;color:var(--txt)">${esc(p.summary || "No detailed business summary available from Yahoo Finance for this symbol.")}</p>
      <button class="go" id="profJumpBtn">Open Chart &amp; Order Ticket →</button>`;
    const jb = $("profJumpBtn");
    if (jb) jb.onclick = () => switchPage("command");
  } catch (e) {
    $("profileBox").innerHTML = `<span class="warn">${esc(e.message)}</span>`;
  }
}

async function loadCryptoGrid() {
  const g = $("cryptoGrid");
  g.innerHTML = '<div class="meta">Loading 24/7 crypto quotes...</div>';
  const cards = await Promise.all(
    CRYPTO_DEFAULTS.map(async (sym) => {
      try {
        const d = await api(`/api/history?symbol=${encodeURIComponent(sym)}&interval=1d`);
        const q = d.quote, ch = q.change_pct || 0;
        return `<div class="card" style="cursor:pointer" data-jump="${esc(sym)}">
          <h4>${esc(sym)} · ${esc(q.source)}</h4>
          <div class="v">${fmtUsd(q.price_usd || q.price)}</div>
          <div class="${ch >= 0 ? "up" : "down"}">${ch >= 0 ? "▲" : "▼"} ${ch.toFixed(2)}%</div>
          <p>Sup: ${fmtNum(d.support, 2)} · Res: ${fmtNum(d.resistance, 2)}</p>
        </div>`;
      } catch {
        return `<div class="card"><h4>${esc(sym)}</h4><div class="meta warn">Unavailable</div></div>`;
      }
    })
  );
  g.innerHTML = cards.join("");
  g.querySelectorAll("[data-jump]").forEach((c) => {
    c.onclick = () => {
      setSymbol(c.dataset.jump);
      switchPage("command");
    };
  });
}

/* ---------- Technicals & Smart Money ---------- */
function renderTechnicals(sig) {
  if (!sig) return;
  const ind = sig.indicators || {};
  $("techMetrics").innerHTML = `
    <div class="card"><h4>Overall Trend</h4><div class="v">${esc(sig.trend)}</div><p>Composite score: ${sig.score}</p></div>
    <div class="card"><h4>EMA 9 / EMA 20</h4><div class="v">${fmtNum(ind.ema_9, 2)} / ${fmtNum(ind.ema_20, 2)}</div><p>Short-term momentum</p></div>
    <div class="card"><h4>EMA 50 / EMA 200</h4><div class="v">${fmtNum(ind.ema_50, 2)} / ${fmtNum(ind.ema_200, 2)}</div><p>Macro trend filter</p></div>
    <div class="card"><h4>RSI(14) / ATR(14)</h4><div class="v">${fmtNum(sig.rsi, 1)} / ${fmtNum(sig.atr, 2)}</div><p>Ann. Volatility: ${fmtNum(sig.volatility, 1)}%</p></div>
    <div class="card"><h4>MACD / Signal</h4><div class="v">${fmtNum(ind.macd, 3)} / ${fmtNum(ind.macd_signal, 3)}</div><p>Hist: ${fmtNum(ind.macd_hist, 3)}</p></div>
    <div class="card"><h4>Bollinger Upper / Lower</h4><div class="v">${fmtNum(ind.bb_upper, 2)} / ${fmtNum(ind.bb_lower, 2)}</div><p>20-bar ±2σ bands</p></div>
  `;
  $("techSignals").innerHTML = (sig.signals || [])
    .map((s) => {
      const cls = s.bias === "Bullish" ? "bull" : s.bias === "Bearish" ? "bear" : "open";
      return `<div class="card">
        <div class="bar" style="justify-content:space-between"><h4>${esc(s.indicator)}</h4><span class="pill ${cls}">${esc(s.bias)}</span></div>
        <p style="margin-top:8px;color:var(--txt)">${esc(s.reason)}</p>
      </div>`;
    })
    .join("");
}

async function loadTechnicals() {
  $("techMetrics").innerHTML = '<div class="meta">Computing technical indicators...</div>';
  try {
    const sig = await api(`/api/signals?symbol=${encodeURIComponent(state.symbol)}&interval=${encodeURIComponent(state.interval)}`);
    state.signalsData = sig;
    renderTechnicals(sig);
  } catch (e) {
    $("techMetrics").innerHTML = `<span class="warn">${esc(e.message)}</span>`;
  }
}

async function loadSmc() {
  $("smcEvents").innerHTML = '<div class="meta">Scanning market structure...</div>';
  try {
    const d = await api(`/api/smc?symbol=${encodeURIComponent(state.symbol)}&interval=${encodeURIComponent(state.interval)}`);
    state.smcData = d;
    $("smcDisclaimer").textContent = d.disclaimer;

    const evs = [...(d.bos_choch || []), ...(d.sweeps || [])];
    $("smcEvents").innerHTML = evs.length
      ? evs.map((e) => `<div style="margin-bottom:6px"><span class="pill open">${esc(e.type)}</span> <span class="meta">${esc(e.explanation || ("Level: " + fmtNum(e.level, 2)))}</span></div>`).join("")
      : '<div class="meta">No BOS/CHOCH or Liquidity Sweep on the latest bar.</div>';

    const obs = d.zones && d.zones.order_blocks ? d.zones.order_blocks : [];
    $("smcZones").innerHTML = obs.length
      ? obs.map((z) => `<div style="margin-bottom:5px"><span class="pill ${z.type.includes("Bull") ? "bull" : "bear"}">${esc(z.type)}</span> ${fmtNum(z.low, 2)} – ${fmtNum(z.high, 2)} <span class="meta">(${esc(z.date)})</span></div>`).join("")
      : '<div class="meta">No recent Order Blocks detected.</div>';

    const fvgs = d.fvg || [], pats = d.candles || [];
    $("smcFvg").innerHTML =
      (fvgs.map((f) => `<div style="margin-bottom:4px"><span class="pill ${f.type.includes("Bull") ? "bull" : "bear"}">${esc(f.type)}</span> ${fmtNum(f.low, 2)} – ${fmtNum(f.high, 2)}</div>`).join("") || '<div class="meta">No recent FVGs.</div>') +
      (pats.map((p) => `<div style="margin-top:6px"><span class="pill warn">${esc(p.pattern)}</span> <span class="meta">${esc(p.explanation)}</span></div>`).join(""));

    $("smcFibs").innerHTML = `<table><thead><tr><th>Fibonacci Level</th><th>Price</th></tr></thead><tbody>
      ${Object.entries(d.fibs || {}).map(([k, v]) => `<tr><td>${esc(k)}</td><td><b>${fmtNum(v, 2)}</b></td></tr>`).join("")}
    </tbody></table>`;

    const tp = d.trade_plan;
    $("smcEntry").value = tp.entry_usd;
    $("smcSl").value = tp.stop_loss_usd;
    $("smcTp").value = tp.take_profit_usd;
    updateSmcRr();
  } catch (e) {
    $("smcEvents").innerHTML = `<span class="warn">${esc(e.message)}</span>`;
  }
}

function updateSmcRr() {
  const e = Number($("smcEntry").value), sl = Number($("smcSl").value), tp = Number($("smcTp").value);
  const risk = Math.abs(e - sl), rew = Math.abs(tp - e);
  const rr = risk > 0 ? rew / risk : 0;
  $("smcRr").textContent = "1 : " + rr.toFixed(2);
}

/* ---------- Watchlist ---------- */
function updateWatchBtn() {
  const watched = state.watchlist.includes(state.symbol);
  $("watchBtn").textContent = watched ? "★ Watching" : "☆ Watch";
  $("watchBtn").classList.toggle("on", watched);
}

async function toggleWatchActive() {
  if (!state.token) { openAuthModal("login"); return; }
  const watched = state.watchlist.includes(state.symbol);
  try {
    const res = watched
      ? await api(`/watchlist/${encodeURIComponent(state.symbol)}`, { method: "DELETE", auth: true })
      : await api("/watchlist", { method: "POST", auth: true, json: { symbol: state.symbol } });
    state.watchlist = res.symbols || [];
    updateWatchBtn();
    toast(watched ? `Removed ${state.symbol} from watchlist` : `Added ${state.symbol} to watchlist`);
  } catch (e) {
    toast(e.message, "err");
  }
}

async function loadWatchlistView() {
  const box = $("wlTable");
  if (!state.token) {
    box.innerHTML = '<div class="meta">Sign in to manage your persistent SQLite watchlist.</div>';
    return;
  }
  if (!state.watchlist.length) {
    box.innerHTML = '<div class="meta">Your watchlist is empty. Add a symbol above!</div>';
    return;
  }
  box.innerHTML = '<div class="meta">Loading watchlist quotes...</div>';
  const rows = await Promise.all(
    state.watchlist.map(async (sym) => {
      try {
        const d = await api(`/api/history?symbol=${encodeURIComponent(sym)}&interval=1d`);
        return { sym, ok: true, q: d.quote, sup: d.support, res: d.resistance };
      } catch {
        return { sym, ok: false };
      }
    })
  );
  box.innerHTML = `<table>
    <thead><tr><th>Symbol</th><th>Price</th><th>USD</th><th>24h %</th><th>Support / Resistance</th><th>Actions</th></tr></thead>
    <tbody>
      ${rows
        .map((r) => {
          if (!r.ok) return `<tr><td><b>${esc(r.sym)}</b></td><td colspan="4" class="warn">Quote unavailable</td><td><button class="btn btn-danger" data-wl-del="${esc(r.sym)}">Remove</button></td></tr>`;
          const ch = r.q.change_pct || 0;
          return `<tr>
            <td><b>${esc(r.sym)}</b></td>
            <td>${esc(fmtNative(r.q.price, r.q.currency))}</td>
            <td>${fmtUsd(r.q.price_usd)}</td>
            <td class="${ch >= 0 ? "up" : "down"}">${ch >= 0 ? "+" : ""}${ch.toFixed(2)}%</td>
            <td>${fmtNum(r.sup, 2)} / ${fmtNum(r.res, 2)}</td>
            <td>
              <button class="btn" data-jump="${esc(r.sym)}">Chart &amp; Trade</button>
              <button class="btn btn-danger" data-wl-del="${esc(r.sym)}">Remove</button>
            </td>
          </tr>`;
        })
        .join("")}
    </tbody>
  </table>`;
  box.querySelectorAll("[data-jump]").forEach((b) => {
    b.onclick = () => {
      setSymbol(b.dataset.jump);
      switchPage("command");
    };
  });
  box.querySelectorAll("[data-wl-del]").forEach((b) => {
    b.onclick = async () => {
      const res = await api(`/watchlist/${encodeURIComponent(b.dataset.wlDel)}`, { method: "DELETE", auth: true });
      state.watchlist = res.symbols || [];
      updateWatchBtn();
      loadWatchlistView();
    };
  });
}

/* ---------- Paper Trading Desk ---------- */
function renderPaperDesk() {
  if (!state.token || !state.analytics) {
    $("ptPositions").innerHTML = '<div class="meta">Sign in to open the paper trading desk.</div>';
    $("ptPending").innerHTML = "";
    $("ptTrades").innerHTML = "";
    return;
  }
  const pos = state.analytics.portfolio.positions || [];
  $("ptPositions").innerHTML = pos.length
    ? `<table><thead><tr><th>Symbol</th><th>Qty</th><th>Avg Cost</th><th>Live Price</th><th>Market Value</th><th>Unrealized P&amp;L</th><th>Actions</th></tr></thead><tbody>
      ${pos
        .map((p) => {
          const up = Number(p.unrealized_pnl_usd);
          const halfQ = (Math.floor(Number(p.qty) * 0.5 * 10000) / 10000).toFixed(4);
          return `<tr>
            <td><b class="cyan" style="cursor:pointer" data-jump="${esc(p.symbol)}">${esc(p.symbol)}</b></td>
            <td>${fmtNum(p.qty, 4)}</td>
            <td>${fmtUsd(p.avg_cost_usd)}</td>
            <td>${p.price_usd ? fmtUsd(p.price_usd) : "Cost fallback"}</td>
            <td>${fmtUsd(p.value_usd)}</td>
            <td class="${up >= 0 ? "up" : "down"}">${fmtUsd(up)} (${p.return_pct}%)</td>
            <td>
              <button class="btn" data-jump="${esc(p.symbol)}">Trade</button>
              <button class="btn" data-close-sym="${esc(p.symbol)}" data-close-qty="${halfQ}">Sell 50%</button>
              <button class="btn btn-danger" data-close-sym="${esc(p.symbol)}" data-close-qty="${esc(p.qty)}">Close</button>
            </td>
          </tr>`;
        })
        .join("")}
      </tbody></table>`
    : '<div class="meta">No open holdings yet. Use the Order Ticket on the right to enter a position.</div>';
  bindPositionActionButtons($("ptPositions"));

  const orders = state.pendingOrders || [];
  $("ptPending").innerHTML = orders.length
    ? `<table><thead><tr><th>ID</th><th>Symbol</th><th>Type</th><th>Side</th><th>Qty</th><th>Trigger (USD)</th><th>Status</th><th>Note</th><th></th></tr></thead><tbody>
      ${orders
        .map((o) => {
          const stCls = o.status === "OPEN" ? "open" : o.status === "FILLED" ? "bull" : o.status === "REJECTED" ? "bear" : "warn";
          return `<tr>
            <td>#${o.id}</td>
            <td><b>${esc(o.symbol)}</b></td>
            <td>${esc(o.order_type)}</td>
            <td class="${o.side === "BUY" ? "up" : "down"}">${esc(o.side)}</td>
            <td>${fmtNum(o.qty, 4)}</td>
            <td>${fmtUsd(o.trigger_price_usd)}</td>
            <td><span class="pill ${stCls}">${esc(o.status)}</span></td>
            <td class="meta">${esc(o.reject_reason || o.note || o.strategy)}</td>
            <td>${o.status === "OPEN" ? `<button class="btn btn-danger" data-cancel-id="${o.id}">Cancel</button>` : ""}</td>
          </tr>`;
        })
        .join("")}
      </tbody></table>`
    : '<div class="meta">No Limit, Stop-Loss, or Take-Profit orders placed yet.</div>';
  bindPositionActionButtons($("ptPending"));

  const tr = state.tradesPage || [];
  $("ptTrades").innerHTML = tr.length
    ? renderTradesTable(tr)
    : '<div class="meta">No executions recorded yet.</div>';
}

function renderTradesTable(trades) {
  return `<table><thead><tr><th>ID</th><th>Time (UTC)</th><th>Symbol</th><th>Side</th><th>Qty</th><th>Price (USD)</th><th>Total (USD)</th><th>Realized P&amp;L</th><th>Strategy / Note</th></tr></thead><tbody>
    ${trades
      .map((t) => {
        const rp = Number(t.realized_pnl_usd);
        return `<tr>
          <td>#${t.id}</td>
          <td class="meta">${esc(t.time)}</td>
          <td><b>${esc(t.symbol)}</b></td>
          <td class="${t.side === "BUY" ? "up" : "down"}"><b>${esc(t.side)}</b></td>
          <td>${fmtNum(t.qty, 4)}</td>
          <td>${fmtUsd(t.price_usd)}</td>
          <td>${fmtUsd(t.total_usd)}</td>
          <td class="${t.side === "SELL" ? (rp >= 0 ? "up" : "down") : "meta"}">${t.side === "SELL" ? fmtUsd(rp) : "—"}</td>
          <td class="meta"><span class="pill open">${esc(t.strategy || "MANUAL")}</span> ${esc(t.note || "")}</td>
        </tr>`;
      })
      .join("")}
  </tbody></table>`;
}

/* ---------- Portfolio & Analytics ---------- */
async function refreshPortfolioPage() {
  await refreshAccountState();
  renderPortfolioPage();
}

function renderPortfolioPage() {
  if (!state.token || !state.analytics) {
    $("portKpis").innerHTML = '<div class="meta">Sign in to inspect portfolio analytics and ledger audit.</div>';
    $("portHoldings").innerHTML = "";
    $("portLedger").innerHTML = "";
    return;
  }
  const an = state.analytics, p = an.portfolio;
  const ret = Number(p.total_return_pct);
  const upnl = Number(an.unrealized_pnl_usd), rpnl = Number(p.realized_pnl_usd);
  $("portKpis").innerHTML = `
    <div class="card"><h4>Total Equity</h4><div class="v">${fmtUsd(p.equity_usd)}</div><p class="${ret >= 0 ? "up" : "down"}">Return: ${ret >= 0 ? "+" : ""}${ret.toFixed(2)}%</p></div>
    <div class="card"><h4>Cash / Exposure</h4><div class="v">${fmtUsd(p.cash_usd)}</div><p>Invested: ${an.exposure_pct}% (${fmtUsd(p.positions_value_usd)})</p></div>
    <div class="card"><h4>Unrealized / Realized</h4><div class="v ${upnl + rpnl >= 0 ? "up" : "down"}">${fmtUsd(upnl + rpnl)}</div><p>Unreal: ${fmtUsd(upnl)} · Real: ${fmtUsd(rpnl)}</p></div>
    <div class="card"><h4>Win Rate / Profit Factor</h4><div class="v">${an.win_rate_pct}%</div><p>PF: ${an.profit_factor === null ? "∞" : an.profit_factor} (${an.wins}W / ${an.losses}L)</p></div>
    <div class="card"><h4>Max Drawdown</h4><div class="v down">${an.max_drawdown_pct}%</div><p>Best: ${fmtUsd(an.best_trade_usd)} · Worst: ${fmtUsd(an.worst_trade_usd)}</p></div>
  `;

  const pos = p.positions || [];
  $("portHoldings").innerHTML = pos.length
    ? `<table><thead><tr><th>Symbol</th><th>Qty</th><th>Avg Cost</th><th>Live Price</th><th>Value</th><th>Unrealized P&amp;L</th><th>Return %</th></tr></thead><tbody>
      ${pos
        .map((x) => {
          const u = Number(x.unrealized_pnl_usd);
          return `<tr>
            <td><b class="cyan" style="cursor:pointer" data-jump="${esc(x.symbol)}">${esc(x.symbol)}</b></td>
            <td>${fmtNum(x.qty, 4)}</td>
            <td>${fmtUsd(x.avg_cost_usd)}</td>
            <td>${x.price_usd ? fmtUsd(x.price_usd) : "Cost"}</td>
            <td>${fmtUsd(x.value_usd)}</td>
            <td class="${u >= 0 ? "up" : "down"}">${fmtUsd(u)}</td>
            <td class="${u >= 0 ? "up" : "down"}">${x.return_pct}%</td>
          </tr>`;
        })
        .join("")}
      </tbody></table>`
    : '<div class="meta">No active positions held.</div>';
  bindPositionActionButtons($("portHoldings"));

  $("portLedger").innerHTML = state.tradesPage.length ? renderTradesTable(state.tradesPage) : '<div class="meta">No trades yet.</div>';
  $("portMoreTradesBtn").style.display = state.tradesNextBefore ? "inline-block" : "none";

  // Equity Curve Lightweight Chart
  const box = $("eqChart");
  if (!eqChart) {
    eqChart = LightweightCharts.createChart(box, {
      autoSize: true,
      layout: { background: { color: "transparent" }, textColor: "#8296ba" },
      grid: { vertLines: { color: "rgba(120,190,255,.07)" }, horzLines: { color: "rgba(120,190,255,.07)" } },
      timeScale: { borderColor: "rgba(120,190,255,.2)", timeVisible: true },
      rightPriceScale: { borderColor: "rgba(120,190,255,.2)" },
    });
    eqSer = eqChart.addAreaSeries({ lineColor: "#3dff9a", topColor: "rgba(61,255,154,.3)", bottomColor: "rgba(61,255,154,.02)", lineWidth: 2 });
  }
  setTimeout(() => {
    eqChart.resize(box.clientWidth, 290);
    const seen = new Set();
    const pts = [];
    (an.equity_curve || []).forEach((c) => {
      const ts = Math.floor(Date.parse(c.time) / 1000);
      if (Number.isFinite(ts) && !seen.has(ts)) {
        seen.add(ts);
        pts.push({ time: ts, value: c.equity_usd });
      }
    });
    pts.sort((a, b) => a.time - b.time);
    eqSer.setData(pts);
    eqChart.timeScale().fitContent();
  }, 30);
}

/* ---------- Backtesting ---------- */
async function runBacktest() {
  const strat = $("btStrat").value, cap = $("btCap").value, sl = $("btSl").value, tp = $("btTp").value, comm = $("btComm").value;
  $("btKpis").innerHTML = '<div class="meta">Running backtest simulation...</div>';
  try {
    const d = await api(`/api/backtest?symbol=${encodeURIComponent(state.symbol)}&interval=${encodeURIComponent(state.interval)}&strategy=${encodeURIComponent(strat)}&capital=${cap}&sl=${sl}&tp=${tp}&comm=${comm}`);
    const retCls = d.total_return_pct >= 0 ? "up" : "down";
    $("btKpis").innerHTML = `
      <div class="card"><h4>Total Return</h4><div class="v ${retCls}">${d.total_return_pct >= 0 ? "+" : ""}${d.total_return_pct}%</div><p>Final Equity: ${fmtUsd(d.final_equity)}</p></div>
      <div class="card"><h4>Win Rate</h4><div class="v">${d.win_rate_pct}%</div><p>${d.num_trades} closed trades</p></div>
      <div class="card"><h4>Max Drawdown</h4><div class="v down">${d.max_drawdown_pct}%</div><p>Peak-to-trough</p></div>
      <div class="card"><h4>Profit Factor</h4><div class="v">${d.profit_factor === null ? "∞" : d.profit_factor}</div><p>${esc(d.strategy)}</p></div>
    `;
    const box = $("btChart");
    if (!btChart) {
      btChart = LightweightCharts.createChart(box, {
        autoSize: true,
        layout: { background: { color: "transparent" }, textColor: "#8296ba" },
        grid: { vertLines: { color: "rgba(120,190,255,.07)" }, horzLines: { color: "rgba(120,190,255,.07)" } },
        timeScale: { borderColor: "rgba(120,190,255,.2)", timeVisible: true },
        rightPriceScale: { borderColor: "rgba(120,190,255,.2)" },
      });
      btSer = btChart.addAreaSeries({ lineColor: "#22e4ff", topColor: "rgba(34,228,255,.28)", bottomColor: "rgba(34,228,255,.02)", lineWidth: 2 });
    }
    setTimeout(() => {
      btChart.resize(box.clientWidth, 290);
      btSer.setData(d.equity_curve || []);
      btChart.timeScale().fitContent();
    }, 30);

    $("btTrades").innerHTML = (d.trades || []).length
      ? `<table><thead><tr><th>Date</th><th>Action</th><th>Price</th><th>P&amp;L</th></tr></thead><tbody>
        ${d.trades.map((t) => `<tr><td>${esc(t.date)}</td><td>${esc(t.action)}</td><td>${fmtNum(t.price, 2)}</td><td class="${t.pnl >= 0 ? "up" : "down"}">${fmtNum(t.pnl, 2)}</td></tr>`).join("")}
      </tbody></table>`
      : '<div class="meta">No trades triggered on this timeframe/strategy.</div>';
  } catch (e) {
    $("btKpis").innerHTML = `<div class="meta warn">${esc(e.message)}</div>`;
  }
}

/* ---------- Settings ---------- */
function renderSettings() {
  $("settingsAuthInfo").innerHTML = state.token
    ? `Signed in as <b class="cyan">@${esc(state.username)}</b>. Bearer session stored in browser.`
    : 'Currently in <b class="warn">Guest Mode</b>. Sign in or launch the Instant Demo Account to trade.';
}

/* ---------- Export CSV ---------- */
function exportTradesCsv() {
  if (!state.tradesPage.length) {
    toast("No trades to export.", "err");
    return;
  }
  const cols = ["id", "time", "symbol", "side", "qty", "price_usd", "total_usd", "realized_pnl_usd", "strategy", "note"];
  const lines = [cols.join(",")].concat(
    state.tradesPage.map((t) => cols.map((c) => `"${String(t[c] ?? "").replace(/"/g, '""')}"`).join(","))
  );
  const blob = new Blob([lines.join("\n")], { type: "text/csv" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `paper_trades_${state.username || "account"}.csv`;
  a.click();
}

/* ---------- Bind Static UI Controls ---------- */
function wireEvents() {
  $("go").onclick = () => setSymbol($("sym").value.trim().toUpperCase());
  $("watchBtn").onclick = toggleWatchActive;
  $("authBtn").onclick = () => openAuthModal("login");
  $("closeAuthBtn").onclick = closeAuthModal;
  $("tabLogin").onclick = () => openAuthModal("login");
  $("tabReg").onclick = () => openAuthModal("reg");
  $("authSubmitBtn").onclick = () => submitAuth($("authUser").value.trim(), $("authPass").value, state.authMode);
  $("demoAuthBtn").onclick = launchDemoAccount;

  $("evalBtn").onclick = () => evaluateTriggers(false);
  $("ptEvalBtn").onclick = () => evaluateTriggers(false);
  $("autoEvalBtn").textContent = "Auto-Eval: " + (state.autoEval ? "ON" : "OFF");
  $("autoEvalBtn").classList.toggle("on", state.autoEval);
  $("autoEvalBtn").onclick = () => {
    state.autoEval = !state.autoEval;
    localStorage.setItem("pt_autoeval", state.autoEval ? "1" : "0");
    $("autoEvalBtn").textContent = "Auto-Eval: " + (state.autoEval ? "ON" : "OFF");
    $("autoEvalBtn").classList.toggle("on", state.autoEval);
  };

  $("overlayToggles").querySelectorAll("[data-ov]").forEach((b) => {
    b.onclick = () => {
      const k = b.dataset.ov;
      state.overlays[k] = !state.overlays[k];
      b.classList.toggle("on", state.overlays[k]);
      redrawChartOverlays();
    };
  });

  $("cmdPredBtn").onclick = () => runAiForecast(true);
  $("pred").onclick = () => runAiForecast(false);
  $("cmdAutoLevelsBtn").onclick = autoFillAiLevels;
  $("ptAutoLevelsBtn").onclick = autoFillAiLevels;
  $("cmdApplyAiBtn").onclick = () => {
    autoFillAiLevels();
    if (state.aiData && state.aiData.trade_signal) {
      state.ticket.side = state.aiData.trade_signal.bias === "SHORT" ? "SELL" : "BUY";
      renderAllTickets();
    }
  };
  $("cmdToPaperBtn").onclick = () => switchPage("paper");

  $("refreshMarketsBtn").onclick = loadGlobalMarkets;
  $("runScanBtn").onclick = runScanner;
  $("loadStockProfileBtn").onclick = loadStockProfile;
  $("cryptoQuickPills").querySelectorAll("[data-csym]").forEach((b) => {
    b.onclick = () => {
      setSymbol(b.dataset.csym);
      switchPage("command");
    };
  });
  $("loadTechBtn").onclick = loadTechnicals;
  $("loadSmcBtn").onclick = loadSmc;
  ["smcEntry", "smcSl", "smcTp"].forEach((id) => $(id).addEventListener("input", updateSmcRr));

  $("smcPlaceMarketBtn").onclick = () => {
    state.ticket.orderType = "MARKET";
    state.ticket.side = "BUY";
    state.ticket.qty = $("smcQty").value || "1";
    state.ticket.slPrice = $("smcSl").value;
    state.ticket.tpPrice = $("smcTp").value;
    state.ticket.strategy = "SMC_ZONE";
    state.ticket.note = "SMC R:R setup";
    state.ticket.idemKey = newIdemKey();
    submitOrderTicket();
  };
  $("smcPlaceLimitBtn").onclick = () => {
    state.ticket.orderType = "LIMIT";
    state.ticket.side = "BUY";
    state.ticket.qty = $("smcQty").value || "1";
    state.ticket.triggerPrice = $("smcEntry").value;
    state.ticket.strategy = "SMC_ZONE";
    state.ticket.note = "SMC Limit entry";
    submitOrderTicket();
  };

  $("wlAddBtn").onclick = async () => {
    if (!state.token) return openAuthModal("login");
    const s = $("wlAddInput").value.trim().toUpperCase();
    if (!s) return;
    try {
      const res = await api("/watchlist", { method: "POST", auth: true, json: { symbol: s } });
      state.watchlist = res.symbols || [];
      $("wlAddInput").value = "";
      updateWatchBtn();
      loadWatchlistView();
    } catch (e) {
      toast(e.message, "err");
    }
  };
  $("wlRefreshBtn").onclick = loadWatchlistView;

  $("ptRefreshBtn").onclick = refreshAccountState;
  $("portRefreshBtn").onclick = refreshPortfolioPage;
  $("portExportBtn").onclick = exportTradesCsv;
  $("portMoreTradesBtn").onclick = async () => {
    if (!state.tradesNextBefore) return;
    const d = await api(`/trades?limit=25&before_id=${state.tradesNextBefore}`, { auth: true });
    state.tradesPage = state.tradesPage.concat(d.trades || []);
    state.tradesNextBefore = d.next_before_id;
    renderPortfolioPage();
  };

  $("btRunBtn").onclick = runBacktest;
  $("btToPaperBtn").onclick = () => switchPage("paper");

  $("settingsAuthBtn").onclick = () => openAuthModal("login");
  $("settingsLogoutBtn").onclick = signOut;
  $("settingsReconcileBtn").onclick = async () => {
    if (!state.token) return openAuthModal("login");
    const r = await api("/account/reconcile", { auth: true });
    $("settingsAuditOut").innerHTML = r.ok
      ? `<span class="up">LEDGER AUDIT PASSED ✓</span> Expected ${fmtUsd(r.expected_cash_usd)} == Actual ${fmtUsd(r.actual_cash_usd)}`
      : `<span class="down">AUDIT MISMATCH!</span> Expected ${fmtUsd(r.expected_cash_usd)} != Actual ${fmtUsd(r.actual_cash_usd)}`;
  };
  $("settingsImportBtn").onclick = async () => {
    if (!state.token) return openAuthModal("login");
    try {
      const r = await api("/account/import-legacy", { method: "POST", auth: true });
      toast(`Imported ${r.imported_trades} legacy trades and ${r.imported_holdings} holdings.`, "ok");
      await refreshAccountState();
    } catch (e) {
      toast("Import failed: " + e.message, "err");
    }
  };
  $("resetAccountBtn").onclick = async () => {
    if (!state.token) return openAuthModal("login");
    if ($("resetConfirmInput").value.trim().toUpperCase() !== "RESET") {
      toast('Type "RESET" in the box to confirm.', "err");
      return;
    }
    try {
      await api("/account/reset", { method: "POST", auth: true, json: { confirm: true } });
      $("resetConfirmInput").value = "";
      toast("Paper trading account reset to $100,000.00.");
      await refreshAccountState();
    } catch (e) {
      toast(e.message, "err");
    }
  };
}

/* ---------- Boot ---------- */
buildNav();
buildTimeframes();
initSearch();
wireEvents();
renderAllTickets();
loadTicker();
loadSymbolData();
refreshAccountState();

setInterval(() => {
  if (state.autoEval && state.token && state.pendingOrders.some((o) => o.status === "OPEN")) {
    evaluateTriggers(true);
  }
}, 15000);
