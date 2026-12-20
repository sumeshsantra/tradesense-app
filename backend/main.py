"""FastAPI app: routing, auth, rate limits, structured logs, metrics, health."""

import json
import logging
import os
import re
import sqlite3
import threading
import time
import uuid
from collections import defaultdict, deque
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Deque, Dict, Literal, Optional

from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import db, hub, service
from .errors import ApiError
from .market import MarketData, YahooMarket

log = logging.getLogger("papertrading")
SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-=^]{0,14}$")
USER_RE = re.compile(r"^[A-Za-z0-9_]{3,32}$")


class JsonFormatter(logging.Formatter):
    def format(self, record):
        out = {"ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"), "level": record.levelname, "msg": record.getMessage()}
        out.update(getattr(record, "ctx", {}))
        return json.dumps(out)


class RateLimiter:
    """Sliding window, in-process. Fine for one server process; use Redis if you ever run several."""

    def __init__(self):
        self.hits: Dict[str, Deque[float]] = defaultdict(deque)
        self.lock = threading.Lock()

    def check(self, key: str, limit: int, window: float):
        now = time.monotonic()
        with self.lock:
            if len(self.hits) > 10_000:
                self.hits = defaultdict(deque, {k: v for k, v in self.hits.items() if v and v[-1] > now - window})
            q = self.hits[key]
            while q and q[0] <= now - window:
                q.popleft()
            if len(q) >= limit:
                raise ApiError(429, "rate_limited", "Too many requests; slow down.")
            q.append(now)


class Metrics:
    def __init__(self):
        self.lock = threading.Lock()
        self.counts: Dict[tuple, int] = defaultdict(int)
        self.dur: Dict[str, float] = defaultdict(float)
        self.started = time.time()

    def observe(self, route: str, method: str, status: int, seconds: float):
        with self.lock:
            self.counts[(route, method, status)] += 1
            self.dur[route] += seconds

    def render(self) -> str:
        lines = ["# TYPE http_requests_total counter"]
        with self.lock:
            for (r, m, s), n in sorted(self.counts.items()):
                lines.append(f'http_requests_total{{route="{r}",method="{m}",status="{s}"}} {n}')
            lines.append("# TYPE http_request_seconds_sum counter")
            for r, d in sorted(self.dur.items()):
                lines.append(f'http_request_seconds_sum{{route="{r}"}} {d:.6f}')
        lines.append(f"process_uptime_seconds {time.time() - self.started:.0f}")
        return "\n".join(lines) + "\n"


class Credentials(BaseModel):
    username: str
    password: str = Field(min_length=8, max_length=128)


class OrderIn(BaseModel):
    symbol: str
    side: Literal["BUY", "SELL"]
    qty: Decimal = Field(gt=0, max_digits=18, decimal_places=6)
    strategy: str = Field(default="MANUAL", max_length=32)
    note: str = Field(default="", max_length=240)
    stop_loss_usd: Optional[Decimal] = Field(default=None, gt=0, max_digits=18, decimal_places=6)
    take_profit_usd: Optional[Decimal] = Field(default=None, gt=0, max_digits=18, decimal_places=6)


class PendingOrderIn(BaseModel):
    symbol: str
    side: Literal["BUY", "SELL"]
    order_type: Literal["LIMIT", "STOP_LOSS", "TAKE_PROFIT"]
    qty: Decimal = Field(gt=0, max_digits=18, decimal_places=6)
    trigger_price_usd: Decimal = Field(gt=0, max_digits=18, decimal_places=6)
    strategy: str = Field(default="MANUAL", max_length=32)
    note: str = Field(default="", max_length=240)


class WatchlistIn(BaseModel):
    symbol: str


class ResetIn(BaseModel):
    confirm: bool = False


def create_app(db_path: Optional[str] = None, market: Optional[MarketData] = None,
               rate_limits: bool = True) -> FastAPI:
    path = db_path or os.environ.get("PT_DB", "trading.db")
    app = FastAPI(title="Paper Trading API", version="1.0.0")
    app.state.db_path, app.state.market = path, market or YahooMarket()
    app.state.limiter, app.state.metrics = RateLimiter(), Metrics()
    conn = db.connect(path)
    db.migrate(conn)
    conn.close()
    if not log.handlers:
        h = logging.StreamHandler()
        h.setFormatter(JsonFormatter())
        log.addHandler(h)
        log.setLevel(logging.INFO)

    def limit(key: str, n: int, window: float = 60.0):
        if rate_limits:
            app.state.limiter.check(key, n, window)

    # ----- plumbing -----
    @app.middleware("http")
    async def observe(request: Request, call_next):
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
        request.state.rid = rid
        t0 = time.perf_counter()
        status = 500
        try:
            resp = await call_next(request)
            status = resp.status_code
            resp.headers["X-Request-ID"] = rid
            return resp
        finally:
            dt_s = time.perf_counter() - t0
            route = getattr(request.scope.get("route"), "path", "unmatched")
            app.state.metrics.observe(route, request.method, status, dt_s)
            log.info("request", extra={"ctx": {"request_id": rid, "method": request.method, "route": route,
                                                "status": status, "ms": round(dt_s * 1000, 1)}})

    def err(request: Request, status: int, code: str, msg: str):
        return JSONResponse({"error": {"code": code, "message": msg, "request_id": getattr(request.state, "rid", None)}},
                            status_code=status)

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, e: ApiError):
        return err(request, e.status, e.code, e.message)

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, e: RequestValidationError):
        first = e.errors()[0]
        return err(request, 422, "invalid_request", f"{'.'.join(str(p) for p in first['loc'])}: {first['msg']}")

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, e: Exception):
        log.error("unhandled", exc_info=e, extra={"ctx": {"request_id": getattr(request.state, "rid", None)}})
        return err(request, 500, "internal_error", "Something went wrong on our side.")

    def get_conn():
        c = db.connect(app.state.db_path)
        try:
            yield c
        finally:
            c.close()

    Conn = Annotated[sqlite3.Connection, Depends(get_conn)]

    def bearer(authorization: Optional[str] = Header(None)) -> str:
        if not authorization or not authorization.lower().startswith("bearer "):
            raise ApiError(401, "not_authenticated", "Send 'Authorization: Bearer <token>'.")
        return authorization[7:].strip()

    def current_user(token: Annotated[str, Depends(bearer)], conn: Conn) -> int:
        uid = service.user_for_token(conn, token)
        if uid is None:
            raise ApiError(401, "invalid_token", "Session expired or invalid. Log in again.")
        return uid

    User = Annotated[int, Depends(current_user)]

    # ----- operations -----
    @app.get("/health")
    def health(conn: Conn):
        conn.execute("SELECT 1 FROM accounts LIMIT 1")      # proves the DB answers and the schema exists
        return {"status": "ok", "schema_version": conn.execute("PRAGMA user_version").fetchone()[0]}

    @app.get("/metrics", response_class=PlainTextResponse)
    def metrics():
        return app.state.metrics.render()

    # ----- auth -----
    @app.post("/auth/register", status_code=201)
    def register(body: Credentials, request: Request, conn: Conn):
        limit(f"reg:{request.client.host if request.client else '?'}", 5)
        if not USER_RE.match(body.username):
            raise ApiError(422, "invalid_username", "Username: 3-32 letters, digits or underscore.")
        service.register(conn, body.username, body.password)
        return {"username": body.username}

    @app.post("/auth/login")
    def login(body: Credentials, request: Request, conn: Conn):
        ip = request.client.host if request.client else "?"
        limit(f"login:{ip}:{body.username.lower()}", 10)
        return {"token": service.login(conn, body.username, body.password), "token_type": "bearer"}

    @app.post("/auth/logout", status_code=204)
    def logout(token: Annotated[str, Depends(bearer)], conn: Conn, _: User):
        service.logout(conn, token)

    # ----- market + trading -----
    def clean_symbol(raw: str) -> str:
        s = raw.strip().upper()
        if not SYMBOL_RE.match(s):
            raise ApiError(422, "invalid_symbol", "Symbol may contain letters, digits and . - = ^ (max 15).")
        return s

    @app.get("/quote/{symbol}")
    def quote(symbol: str, _: User):
        s = clean_symbol(symbol)
        q = app.state.market.quote(s)
        rate = app.state.market.usd_rate(q.currency)
        return {"symbol": s, "price": str(q.price), "currency": q.currency, "price_usd": str(q.price * rate)}

    @app.post("/orders", status_code=201)
    def order(body: OrderIn, user: User, conn: Conn,
              idempotency_key: Annotated[Optional[str], Header()] = None):
        if not idempotency_key or not (8 <= len(idempotency_key) <= 100):
            raise ApiError(400, "idempotency_key_required", "Send an Idempotency-Key header (8-100 chars, e.g. a UUID).")
        limit(f"order:{user}", 30)
        t = service.place_order(
            conn,
            app.state.market,
            user,
            idempotency_key,
            clean_symbol(body.symbol),
            body.side,
            body.qty,
            strategy=body.strategy,
            note=body.note,
            stop_loss_usd=body.stop_loss_usd,
            take_profit_usd=body.take_profit_usd,
        )
        log.info("order", extra={"ctx": {"user_id": user, "symbol": t["symbol"], "side": t["side"],
                                          "trade_id": t["id"], "replayed": t["replayed"]}})
        return JSONResponse(t, status_code=200 if t["replayed"] else 201)

    @app.post("/orders/pending", status_code=201)
    def create_pending(body: PendingOrderIn, user: User, conn: Conn):
        limit(f"pending:{user}", 30)
        return service.create_pending_order(
            conn,
            user,
            clean_symbol(body.symbol),
            body.side,
            body.order_type,
            body.qty,
            body.trigger_price_usd,
            strategy=body.strategy,
            note=body.note,
        )

    @app.get("/orders/pending")
    def list_pending(user: User, conn: Conn, status: Optional[str] = Query(None, max_length=20)):
        return {"orders": service.list_pending_orders(conn, user, status)}

    @app.delete("/orders/pending/{order_id}")
    def cancel_pending(order_id: int, user: User, conn: Conn):
        return service.cancel_pending_order(conn, user, order_id)

    @app.post("/orders/pending/evaluate")
    def evaluate_pending(user: User, conn: Conn):
        limit(f"eval:{user}", 60)
        return service.evaluate_pending_orders(conn, app.state.market, user)

    @app.get("/account")
    def account(user: User, conn: Conn):
        return service.account_summary(conn, user)

    @app.get("/portfolio")
    def portfolio(user: User, conn: Conn):
        return service.portfolio(conn, app.state.market, user)

    @app.get("/analytics")
    def analytics(user: User, conn: Conn):
        return service.portfolio_analytics(conn, app.state.market, user)

    @app.get("/trades")
    def trades(user: User, conn: Conn, limit_: Annotated[int, Query(alias="limit", ge=1, le=200)] = 50,
               before_id: Optional[int] = Query(None, ge=1)):
        return service.list_trades(conn, user, limit_, before_id)

    @app.get("/watchlist")
    def watchlist(user: User, conn: Conn):
        return {"symbols": service.list_watchlist(conn, user)}

    @app.post("/watchlist", status_code=201)
    def add_watchlist(body: WatchlistIn, user: User, conn: Conn):
        return {"symbols": service.add_watchlist(conn, user, clean_symbol(body.symbol))}

    @app.delete("/watchlist/{symbol}")
    def remove_watchlist(symbol: str, user: User, conn: Conn):
        return {"symbols": service.remove_watchlist(conn, user, clean_symbol(symbol))}

    @app.get("/account/reconcile")
    def reconcile(user: User, conn: Conn):
        return service.reconcile(conn, user)

    @app.post("/account/reset")
    def reset(body: ResetIn, user: User, conn: Conn):
        if not body.confirm:
            raise ApiError(400, "confirmation_required", 'Send {"confirm": true} to wipe your holdings and history.')
        service.reset_account(conn, user)
        return service.account_summary(conn, user)

    @app.post("/account/import-legacy")
    def import_legacy(user: User, conn: Conn):
        legacy_path = str(Path(__file__).resolve().parent.parent / "paper_trading.db")
        return service.import_legacy_db(conn, user, legacy_path)

    app.include_router(hub.router)

    frontend_dir = Path(__file__).resolve().parent.parent / "frontend"
    if frontend_dir.is_dir():
        app.mount("/", StaticFiles(directory=str(frontend_dir), html=True), name="frontend")

    return app


app = None  # `uvicorn backend.main:create_app --factory` builds the real app
