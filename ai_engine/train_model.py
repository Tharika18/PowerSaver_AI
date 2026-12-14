"""Train and compare Linear Regression and Random Forest models."""
import json
import os
import joblib
import numpy as np
import pandas as pd
from sklearn.linear_model import LinearRegression
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score


def _chrono_split(X, y, frac=0.8):
    n = len(X)
    split = min(max(1, int(n * frac)), n - 1)
    return X.iloc[:split], X.iloc[split:], y.iloc[:split], y.iloc[split:]


def train(feature_df: pd.DataFrame, model_dir: str) -> dict:
    required = ["units", "lag1", "lag2", "roll3"]
    missing = [c for c in required if c not in feature_df.columns]
    if missing:
        raise ValueError("Missing training columns: " + ", ".join(missing))
    clean = feature_df[required].replace([np.inf, -np.inf], np.nan).dropna()
    if len(clean) < 8:
        raise ValueError("Not enough valid time-series rows to train (need at least 8).")

    X, y = clean[["lag1", "lag2", "roll3"]], clean["units"]
    Xtr, Xte, ytr, yte = _chrono_split(X, y)
    results = {}
    os.makedirs(model_dir, exist_ok=True)

    candidates = [
        ("LinearRegression", LinearRegression()),
        ("RandomForest", RandomForestRegressor(
            n_estimators=200, random_state=42, min_samples_leaf=2, n_jobs=-1
        )),
    ]
    for name, model in candidates:
        model.fit(Xtr, ytr)
        predicted = model.predict(Xte)
        results[name] = {
            "mae": float(mean_absolute_error(yte, predicted)),
            "rmse": float(np.sqrt(mean_squared_error(yte, predicted))),
            "r2": float(r2_score(yte, predicted)) if len(yte) > 1 else None,
            "rows": int(len(clean)),
            "test_rows": int(len(yte)),
        }
        joblib.dump(model, os.path.join(model_dir, f"{name}.joblib"))

    best = min(candidates, key=lambda item: results[item[0]]["rmse"])[0]
    manifest = {
        "active_model": best,
        "feature_columns": ["lag1", "lag2", "roll3"],
        "target": "units_kwh",
        "trained_rows": int(len(clean)),
    }
    temp_path = os.path.join(model_dir, "active_model.json.tmp")
    with open(temp_path, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2)
    os.replace(temp_path, os.path.join(model_dir, "active_model.json"))
    results["best"] = best
    return results
