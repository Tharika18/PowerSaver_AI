import os
import json
import pandas as pd
import joblib

from sklearn.compose import ColumnTransformer
from sklearn.preprocessing import OneHotEncoder
from sklearn.pipeline import Pipeline
from sklearn.impute import SimpleImputer
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import LinearRegression
from sklearn.model_selection import train_test_split
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score

import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from config import Config

dataset_path = os.path.join(Config.DATASET_DIR, "electricity_bill_dataset.csv")
output_dir = os.environ.get("POWERSAVER_MODEL_OUTPUT_DIR", os.path.join(Config.MODEL_FOLDER, "bill_amount"))
os.makedirs(output_dir, exist_ok=True)

df = pd.read_csv(dataset_path)
df.columns = df.columns.str.strip()

target = "ElectricityBill"
numeric = [
    "Fan", "Refrigerator", "AirConditioner", "Television",
    "Monitor", "MotorPump", "Month", "MonthlyHours", "TariffRate"
]
categorical = ["City", "Company"]
features = numeric + categorical

missing = [c for c in features + [target] if c not in df.columns]
if missing:
    raise ValueError(f"Missing dataset columns: {missing}")

df = df[features + [target]].copy()
for col in numeric + [target]:
    df[col] = pd.to_numeric(df[col], errors="coerce")

df = df.dropna(subset=[target])
df = df[df[target] >= 0]

X = df[features]
y = df[target]

if len(df) < 20:
    raise ValueError("Not enough valid rows to train the bill amount model.")

X_train, X_test, y_train, y_test = train_test_split(
    X, y, test_size=0.20, random_state=42
)

numeric_pipe = Pipeline([
    ("imputer", SimpleImputer(strategy="median"))
])
categorical_pipe = Pipeline([
    ("imputer", SimpleImputer(strategy="most_frequent")),
    ("encoder", OneHotEncoder(handle_unknown="ignore"))
])

preprocessor = ColumnTransformer([
    ("numeric", numeric_pipe, numeric),
    ("categorical", categorical_pipe, categorical)
])

models = {
    "LinearRegression": LinearRegression(),
    "RandomForest": RandomForestRegressor(
        n_estimators=250,
        random_state=42,
        n_jobs=-1,
        min_samples_leaf=2
    )
}

results = {}
trained = {}

for name, estimator in models.items():
    pipeline = Pipeline([
        ("preprocessor", preprocessor),
        ("model", estimator)
    ])
    pipeline.fit(X_train, y_train)
    predictions = pipeline.predict(X_test)

    results[name] = {
        "mae": float(mean_absolute_error(y_test, predictions)),
        "rmse": float(mean_squared_error(y_test, predictions) ** 0.5),
        "r2": float(r2_score(y_test, predictions)),
        "test_rows": int(len(y_test))
    }
    trained[name] = pipeline
    joblib.dump(pipeline, os.path.join(output_dir, f"{name}.joblib"))

best = min(results, key=lambda name: results[name]["mae"])

with open(os.path.join(output_dir, "metrics.json"), "w") as f:
    json.dump(results, f, indent=2)

with open(os.path.join(output_dir, "bill_amount_active_model.json"), "w") as f:
    json.dump({
        "active_model": best,
        "target": target,
        "features": features,
        "training_rows": int(len(X_train)),
        "testing_rows": int(len(X_test)),
        "note": "Predicts electricity bill amount in the dataset; it does not predict kWh."
    }, f, indent=2)

print("Bill amount model training completed!")
print("Dataset rows:", len(df))
print("Training rows:", len(X_train))
print("Testing rows:", len(X_test))
print("Best model:", best)
print("Metrics:", json.dumps(results[best], indent=2))
print("Saved folder:", output_dir)
