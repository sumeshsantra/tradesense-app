"""Chronological AI Prediction Engine with walk-forward validation (no data leakage)."""
from __future__ import annotations

from typing import Dict, List

import numpy as np
import pandas as pd
from sklearn.ensemble import (
    ExtraTreesRegressor,
    GradientBoostingRegressor,
    HistGradientBoostingRegressor,
    RandomForestRegressor,
)
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error
from sklearn.neighbors import KNeighborsRegressor
from sklearn.neural_network import MLPRegressor
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

try:
    from xgboost import XGBRegressor
    HAS_XGB = True
except Exception:
    HAS_XGB = False


def _build_features(df: pd.DataFrame, horizon: int = 1) -> pd.DataFrame:
    feat = pd.DataFrame(index=df.index)
    close = df["Close"]
    feat["ret_1"] = close.pct_change(1)
    feat["ret_3"] = close.pct_change(3)
    feat["ret_5"] = close.pct_change(5)
    feat["ret_10"] = close.pct_change(10)
    feat["vol_10"] = feat["ret_1"].rolling(10).std()
    feat["ema9_dist"] = (close / df["EMA_9"] - 1.0) if "EMA_9" in df.columns else 0.0
    feat["ema20_dist"] = (close / df["EMA_20"] - 1.0) if "EMA_20" in df.columns else 0.0
    feat["rsi"] = df["RSI"] / 100.0 if "RSI" in df.columns else 0.5
    feat["macd_hist"] = df["MACD_Hist"] if "MACD_Hist" in df.columns else 0.0
    feat["hl_range"] = (df["High"] - df["Low"]) / close.replace(0, np.nan)
    feat["target_ret"] = close.shift(-horizon) / close - 1.0
    return feat.dropna()


def _get_models() -> Dict[str, object]:
    models = {
        "Ridge Regression": make_pipeline(StandardScaler(), Ridge(alpha=1.0)),
        "Random Forest": RandomForestRegressor(n_estimators=120, max_depth=6, random_state=42, n_jobs=-1),
        "Extra Trees": ExtraTreesRegressor(n_estimators=120, max_depth=6, random_state=42, n_jobs=-1),
        "Gradient Boosting": GradientBoostingRegressor(n_estimators=100, max_depth=3, learning_rate=0.05, random_state=42),
        "Neural Network": make_pipeline(StandardScaler(), MLPRegressor(hidden_layer_sizes=(32, 16), max_iter=300, random_state=42)),
    }
    if HAS_XGB:
        models["XGBoost"] = XGBRegressor(n_estimators=100, max_depth=3, learning_rate=0.05, random_state=42, verbosity=0)
    return models


def run_ai_predictions(df: pd.DataFrame, horizon: int = 1, test_ratio: float = 0.2) -> Dict:
    """Train all models chronologically, evaluate on out-of-sample tail, and forecast next horizon."""
    if len(df) < 80:
        return {"error": "At least 80 bars of historical data are required for chronological AI training."}

    feat = _build_features(df, horizon=horizon)
    if len(feat) < 50:
        return {"error": "Insufficient valid feature rows after indicator warm-up."}

    feature_cols = [c for c in feat.columns if c != "target_ret"]
    X = feat[feature_cols].values
    y = feat["target_ret"].values

    split = max(30, int(len(feat) * (1.0 - test_ratio)))
    X_train, X_test = X[:split], X[split:]
    y_train, y_test = y[:split], y[split:]

    current_price = float(df["Close"].iloc[-1])
    latest_X = feat[feature_cols].iloc[[-1]].values

    models = _get_models()
    results: List[Dict] = []
    test_preds_all = []
    next_rets = []

    for name, model in models.items():
        try:
            model.fit(X_train, y_train)
            y_pred_test = model.predict(X_test)
            mae = float(mean_absolute_error(y_test, y_pred_test)) * current_price
            rmse = float(np.sqrt(mean_squared_error(y_test, y_pred_test))) * current_price
            dir_acc = float(np.mean(np.sign(y_pred_test) == np.sign(y_test)) * 100.0)

            # Refit on all available labeled data for forward forecast
            model.fit(X, y)
            next_ret = float(model.predict(latest_X)[0])
            pred_price = current_price * (1.0 + next_ret)
            resid_std = float(np.std(y_test - y_pred_test))

            test_preds_all.append(y_pred_test)
            next_rets.append(next_ret)

            results.append({
                "Model": name,
                "Predicted Price": pred_price,
                "Expected Move %": next_ret * 100.0,
                "Low Range": current_price * (1.0 + next_ret - 1.96 * resid_std),
                "High Range": current_price * (1.0 + next_ret + 1.96 * resid_std),
                "MAE": mae,
                "RMSE": rmse,
                "Directional Accuracy %": dir_acc,
            })
        except Exception:
            continue

    if not results:
        return {"error": "All models failed to train on this dataset."}

    # Ensemble
    ens_test = np.mean(np.vstack(test_preds_all), axis=0)
    ens_ret = float(np.mean(next_rets))
    ens_std = float(np.std(y_test - ens_test))
    results.append({
        "Model": "Ensemble (Mean)",
        "Predicted Price": current_price * (1.0 + ens_ret),
        "Expected Move %": ens_ret * 100.0,
        "Low Range": current_price * (1.0 + ens_ret - 1.96 * ens_std),
        "High Range": current_price * (1.0 + ens_ret + 1.96 * ens_std),
        "MAE": float(mean_absolute_error(y_test, ens_test)) * current_price,
        "RMSE": float(np.sqrt(mean_squared_error(y_test, ens_test))) * current_price,
        "Directional Accuracy %": float(np.mean(np.sign(ens_test) == np.sign(y_test)) * 100.0),
    })

    return {
        "current_price": current_price,
        "horizon_bars": horizon,
        "train_rows": len(X_train),
        "test_rows": len(X_test),
        "results": pd.DataFrame(results),
        "disclaimer": "AI forecasts are experimental statistical estimates, not financial advice or guaranteed returns.",
    }


PREDICTOR_MODELS = {
    "Hist Gradient Boosting": lambda: HistGradientBoostingRegressor(max_depth=3, learning_rate=0.03, random_state=42),
    "K-Nearest Neighbours": lambda: make_pipeline(StandardScaler(), KNeighborsRegressor(n_neighbors=50)),
    "Ridge Regression": lambda: make_pipeline(StandardScaler(), Ridge(alpha=1.0)),
    "Random Forest": lambda: RandomForestRegressor(n_estimators=200, min_samples_leaf=5, n_jobs=-1, random_state=42),
    "Extra Trees": lambda: ExtraTreesRegressor(n_estimators=200, min_samples_leaf=5, n_jobs=-1, random_state=42),
    "Gradient Boosting": lambda: GradientBoostingRegressor(n_estimators=200, max_depth=3, learning_rate=0.05, subsample=0.8, random_state=42),
    "Neural Network": lambda: make_pipeline(StandardScaler(), MLPRegressor(hidden_layer_sizes=(64, 32), max_iter=500, early_stopping=True, random_state=42)),
}


def _make_predictor_features(df: pd.DataFrame) -> pd.DataFrame:
    c = df["Close"]
    f = pd.DataFrame(index=df.index)
    f["ret1"] = c.pct_change()
    for lag in (2, 3, 5, 10, 20):
        f[f"ret{lag}"] = c.pct_change(lag)
    f["sma10_ratio"] = c / c.rolling(10).mean()
    f["sma50_ratio"] = c / c.rolling(50).mean()
    f["volatility10"] = f["ret1"].rolling(10).std()
    f["hl_range"] = (df["High"] - df["Low"]) / c.replace(0, np.nan)
    f["vol_change"] = df["Volume"].pct_change().replace([np.inf, -np.inf], np.nan).fillna(0)
    d = c.diff()
    gain = d.clip(lower=0).rolling(14).mean()
    loss = (-d.clip(upper=0)).rolling(14).mean()
    f["rsi14"] = 100 - 100 / (1 + gain / loss)
    return f.replace([np.inf, -np.inf], np.nan)


def run_stock_predictor(df: pd.DataFrame, chosen_models: List[str], test_pct: int = 20) -> Dict:
    """Train selected models chronologically and return next-bar forecasts plus test-period series."""
    if len(df) < 120:
        return {"error": "Not enough data (need at least 120 bars) for AI Stock Predictor."}
    if not chosen_models:
        return {"error": "Select at least one model."}

    X = _make_predictor_features(df)
    data = X.copy()
    data["target"] = df["Close"].shift(-1) / df["Close"] - 1
    latest = X.iloc[[-1]]
    data = data.dropna()
    if len(data) < 60 or latest.isna().any(axis=None):
        return {"error": "Insufficient valid feature rows after indicator warm-up."}

    feats = [c for c in data.columns if c != "target"]
    split = max(30, int(len(data) * (1 - test_pct / 100.0)))
    train, test = data.iloc[:split], data.iloc[split:]
    if len(test) < 10:
        return {"error": "Test split too small; increase Test % or use a longer timeframe."}

    actual = test["target"].values
    base_acc = float(np.mean(actual > 0))
    last_close = float(df["Close"].iloc[-1])

    res = {}
    for n in chosen_models:
        if n not in PREDICTOR_MODELS:
            continue
        m = PREDICTOR_MODELS[n]()
        m.fit(train[feats], train["target"])
        res[n] = (m.predict(test[feats]), float(m.predict(latest[feats])[0]))

    if not res:
        return {"error": "No valid models were trained."}

    if len(res) > 1:
        res["Ensemble (average)"] = (
            np.mean([v[0] for v in res.values()], axis=0),
            float(np.mean([v[1] for v in res.values()])),
        )

    acc = {n: float(np.mean(np.sign(p) == np.sign(actual))) for n, (p, _) in res.items()}
    best = max(acc, key=acc.get)
    ups = sum(1 for n, (_, r) in res.items() if r > 0 and not n.startswith("Ensemble"))

    return {
        "last_close": last_close,
        "last_date": df.index[-1],
        "num_bars": len(df),
        "test_index": test.index,
        "actual": actual,
        "base_acc": base_acc,
        "res": res,
        "acc": acc,
        "best": best,
        "ups": ups,
        "total_models": len(chosen_models),
    }
