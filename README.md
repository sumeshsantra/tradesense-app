# AI Market Hub · Quantum Paper Trading Platform

FastAPI + SQLite (WAL) Paper Trading Backend + Futuristic Web Command Center (`frontend/`) + Streamlit Analytics Terminal (`app.py`).

## Quick Start (Futuristic Web Command Center + API)

```powershell
pip install -r requirements.txt
uvicorn backend.main:create_app --factory --port 8000
```

Open **http://127.0.0.1:8000** for the Futuristic Command Center, or **http://127.0.0.1:8000/docs** for interactive API docs.

*(Optional)* Run the Streamlit terminal alongside or standalone:
```powershell
streamlit run app.py
```

Run all tests:
```powershell
python -m pytest -q tests
```

## Key Capabilities & API Endpoints

- **Auth:** `POST /auth/register`, `POST /auth/login`, `POST /auth/logout` (scrypt + 7-day bearer tokens)
- **Paper Trading:** `POST /orders` (idempotent `Idempotency-Key`, USD micro-dollar accounting, optional `stop_loss_usd` & `take_profit_usd` brackets, `strategy` & `note` journal)
- **Pending Trigger Orders:** `POST /orders/pending`, `GET /orders/pending`, `DELETE /orders/pending/{id}`, `POST /orders/pending/evaluate` (Limit Buy/Sell, Stop-Loss, Take-Profit)
- **Portfolio & Analytics:** `GET /account`, `GET /portfolio`, `GET /analytics` (Win Rate, Profit Factor, Max Drawdown, Equity Curve), `GET /trades`, `GET /account/reconcile`, `POST /account/reset`
- **Watchlists & Legacy Migration:** `GET / POST /watchlist`, `DELETE /watchlist/{symbol}`, `POST /account/import-legacy`
- **Market, AI & Strategy Hub (`/api/*`):** `/api/history`, `/api/ticker`, `/api/search`, `/api/profile`, `/api/signals`, `/api/smc`, `/api/predict`, `/api/backtest`, `/api/scanner`
- **Health & Metrics:** `GET /health`, `GET /metrics`
