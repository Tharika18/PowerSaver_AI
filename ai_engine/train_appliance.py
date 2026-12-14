import os, json, glob
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from config import Config
import numpy as np
import pandas as pd
import joblib
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DATA = Config.DATASET_DIR
OUT = os.environ.get("POWERSAVER_MODEL_OUTPUT_DIR", os.path.join(BASE, "trained_models", "appliance"))
os.makedirs(OUT, exist_ok=True)

metadata_path = os.path.join(DATA, "0_smart_plugs_devices.csv")
if not os.path.isfile(metadata_path):
    raise SystemExit("ERROR: Appliance metadata CSV not found.")

metadata = pd.read_csv(metadata_path)
required = {"files_names", "appliance_category"}
if not required.issubset(metadata.columns):
    raise SystemExit("ERROR: Metadata columns are missing.")

hourly_parts = []
failed = []

print("Preparing hourly appliance energy data...")

for _, item in metadata.iterrows():
    filename = item.get("files_names")
    if pd.isna(filename):
        continue

    path = os.path.join(DATA, os.path.basename(str(filename)))
    if not os.path.isfile(path):
        failed.append((filename, "File not found"))
        continue

    try:
        hourly = {}
        for chunk in pd.read_csv(path, usecols=["timestamp", "power"], chunksize=200000):
            chunk["timestamp"] = pd.to_datetime(chunk["timestamp"], errors="coerce", utc=True)
            chunk["power"] = pd.to_numeric(chunk["power"], errors="coerce")
            chunk = chunk.dropna(subset=["timestamp", "power"])
            chunk = chunk[chunk["power"] >= 0]
            if chunk.empty:
                continue

            # Source readings are in watts at one-second intervals.
            chunk["hour"] = chunk["timestamp"].dt.floor("h")
            grouped = chunk.groupby("hour")["power"].sum() / 3600000
            for hour, energy in grouped.items():
                hourly[hour] = hourly.get(hour, 0.0) + float(energy)

        if not hourly:
            failed.append((filename, "No valid readings"))
            continue

        part = pd.DataFrame({
            "hour": list(hourly.keys()),
            "units_kwh": list(hourly.values())
        }).sort_values("hour")

        part["category"] = str(item.get("appliance_category", "Unknown"))
        part["device"] = os.path.basename(str(filename))
        hourly_parts.append(part)
        print("Processed:", os.path.basename(str(filename)))

    except Exception as exc:
        failed.append((filename, str(exc)))

if not hourly_parts:
    raise SystemExit("ERROR: No appliance data could be processed.")

data = pd.concat(hourly_parts, ignore_index=True)
data.to_csv(os.path.join(OUT, "hourly_appliance_energy.csv"), index=False)

frames = []
categories = sorted(data["category"].unique())
category_ids = {name: i for i, name in enumerate(categories)}

for device, group in data.groupby("device"):
    group = group.sort_values("hour").copy()
    group["lag1"] = group["units_kwh"].shift(1)
    group["lag2"] = group["units_kwh"].shift(2)
    group["roll3"] = group["units_kwh"].shift(1).rolling(3).mean()
    group["category_id"] = group["category"].map(category_ids)
    group["hour_of_day"] = group["hour"].dt.hour
    group["day_of_week"] = group["hour"].dt.dayofweek
    group = group.replace([np.inf, -np.inf], np.nan).dropna(
        subset=["lag1", "lag2", "roll3"]
    )
    if len(group) < 10:
        continue

    split = max(1, int(len(group) * 0.8))
    group["is_test"] = False
    group.iloc[split:, group.columns.get_loc("is_test")] = True
    frames.append(group)

if not frames:
    raise SystemExit("ERROR: Not enough hourly history to train.")

all_data = pd.concat(frames, ignore_index=True)
features = ["lag1", "lag2", "roll3", "category_id", "hour_of_day", "day_of_week"]
train = all_data[~all_data["is_test"]]
test = all_data[all_data["is_test"]]

if len(train) < 20 or len(test) < 5:
    raise SystemExit("ERROR: Not enough training/testing rows.")

X_train, y_train = train[features], train["units_kwh"]
X_test, y_test = test[features], test["units_kwh"]

models = {
    "LinearRegression": LinearRegression(),
    "RandomForest": RandomForestRegressor(
        n_estimators=100, random_state=42, min_samples_leaf=2, n_jobs=-1
    )
}
results = {}

for name, model in models.items():
    model.fit(X_train, y_train)
    predicted = np.maximum(0, model.predict(X_test))
    results[name] = {
        "mae": float(mean_absolute_error(y_test, predicted)),
        "rmse": float(np.sqrt(mean_squared_error(y_test, predicted))),
        "r2": float(r2_score(y_test, predicted)) if len(y_test) > 1 else None
    }
    joblib.dump(model, os.path.join(OUT, name + ".joblib"))

best = min(results, key=lambda name: results[name]["rmse"])
manifest = {
    "active_model": best,
    "feature_columns": features,
    "categories": category_ids,
    "target": "hourly_units_kwh",
    "training_rows": int(len(train)),
    "testing_rows": int(len(test)),
    "devices": int(data["device"].nunique()),
    "note": "Appliance-level hourly estimate; not whole-household bill consumption."
}
with open(os.path.join(OUT, "appliance_active_model.json"), "w") as f:
    json.dump(manifest, f, indent=2)
with open(os.path.join(OUT, "metrics.json"), "w") as f:
    json.dump(results, f, indent=2)

print("\n========== TRAINING COMPLETE ==========")
print("Devices processed:", data["device"].nunique())
print("Failed files:", len(failed))
print("Hourly records:", len(data))
print("Training rows:", len(train))
print("Testing rows:", len(test))
print("Best model:", best)
print("Metrics:", results[best])
print("Saved in:", OUT)
if failed:
    print("First errors:", failed[:5])
