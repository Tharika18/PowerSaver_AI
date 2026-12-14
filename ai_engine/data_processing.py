"""Dataset inspection and conservative time-series feature preparation.

Only a column that represents actual electricity consumption in kWh is accepted.
Bill amount, appliance hours and tariff values are not interchangeable with kWh.
"""
import os
import glob
import pandas as pd
import numpy as np

KWH_COLUMNS = (
    "units_kwh", "unit_kwh", "consumption_kwh", "electricity_consumption_kwh",
    "energy_kwh", "kwh", "units"
)
DATE_COLUMNS = ("billing_date", "date", "timestamp", "datetime", "month_date")


def inspect_bill_dataset(path: str) -> dict:
    if not os.path.exists(path):
        return {"exists": False, "path": path}
    df = pd.read_csv(path)
    return {
        "exists": True,
        "path": path,
        "rows": int(len(df)),
        "columns": list(df.columns),
        "missing": df.isna().sum().to_dict(),
        "duplicates": int(df.duplicated().sum()),
        "head": df.head(5).to_dict(orient="records"),
    }


def load_and_clean_bills(path: str) -> pd.DataFrame:
    df = pd.read_csv(path)
    df.columns = [str(c).strip() for c in df.columns]
    normalized = {c.lower().replace(" ", "_"): c for c in df.columns}
    kwh_col = next((normalized[k] for k in KWH_COLUMNS if k in normalized), None)
    if not kwh_col:
        raise ValueError(
            "Dataset has no recognised electricity-consumption column in kWh. "
            "Provide a real Units_kWh / Consumption_kWh / kWh column. "
            "Bill amount, MonthlyHours and TariffRate cannot be converted into actual kWh."
        )
    df = df.drop_duplicates()
    df[kwh_col] = pd.to_numeric(df[kwh_col], errors="coerce")
    df = df.dropna(subset=[kwh_col])
    df = df[df[kwh_col] >= 0].copy()
    if df.empty:
        raise ValueError("No valid non-negative kWh records were found.")
    # Normalize the target column name so downstream code has one stable contract.
    df["units_kwh"] = df[kwh_col].astype(float)
    return df


def build_feature_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Build lag features from real kWh values in chronological/input order."""
    low = {str(c).lower().replace(" ", "_"): c for c in df.columns}
    kwh_col = low.get("units_kwh")
    if not kwh_col:
        kwh_col = next((low[k] for k in KWH_COLUMNS if k in low), None)
    if not kwh_col:
        raise ValueError("No actual kWh target column is available for training.")

    units = pd.to_numeric(df[kwh_col], errors="coerce")
    work = pd.DataFrame({"units": units})
    date_col = next((low[k] for k in DATE_COLUMNS if k in low), None)
    if date_col:
        dates = pd.to_datetime(df[date_col], errors="coerce")
        work["_sort_date"] = dates
        work = work.dropna(subset=["_sort_date"]).sort_values("_sort_date")
    else:
        month_col = low.get("month")
        year_col = low.get("year")
        if month_col:
            work["_month"] = pd.to_numeric(df.loc[work.index, month_col], errors="coerce")
            if year_col:
                work["_year"] = pd.to_numeric(df.loc[work.index, year_col], errors="coerce")
                work = work.sort_values(["_year", "_month"])
            else:
                work = work.sort_values("_month")
    work = work.dropna(subset=["units"])
    work = work[work["units"] >= 0]
    work = work.reset_index(drop=True)
    if len(work) < 8:
        raise ValueError(f"Only {len(work)} usable kWh rows remain; at least 8 are required.")
    work["lag1"] = work["units"].shift(1)
    work["lag2"] = work["units"].shift(2)
    work["roll3"] = work["units"].shift(1).rolling(3).mean()
    result = work[["units", "lag1", "lag2", "roll3"]].dropna().reset_index(drop=True)
    if len(result) < 5:
        raise ValueError("Not enough rows remain after creating historical lag features.")
    return result


def inspect_dataset_dir(dataset_dir: str) -> dict:
    result = {"dir": dataset_dir, "exists": os.path.isdir(dataset_dir), "files": []}
    if not result["exists"]:
        return result
    for path in sorted(glob.glob(os.path.join(dataset_dir, "*.csv"))):
        try:
            df = pd.read_csv(path, nrows=2000)
            result["files"].append({
                "name": os.path.basename(path),
                "rows_sampled": int(len(df)),
                "columns": list(df.columns),
                "missing_sample": int(df.isna().sum().sum()),
            })
        except Exception as exc:
            result["files"].append({"name": os.path.basename(path), "error": str(exc)})
    return result



# ---------- Appliance Dataset Processing ----------

def calculate_appliance_energy(path: str) -> dict:
    """Calculate energy consumption from timestamped power readings."""
    df = pd.read_csv(path, usecols=["timestamp", "power"])

    df["timestamp"] = pd.to_datetime(
        df["timestamp"], errors="coerce", utc=True
    )
    df["power"] = pd.to_numeric(df["power"], errors="coerce")

    df = df.dropna(subset=["timestamp", "power"])
    df = df[df["power"] >= 0]
    df = df.sort_values("timestamp")
    df = df.drop_duplicates(subset=["timestamp"], keep="last")

    if len(df) < 2:
        raise ValueError("Not enough valid power readings.")

    # Estimate energy between consecutive readings.
    seconds = df["timestamp"].diff().dt.total_seconds()
    valid = seconds.notna() & (seconds > 0) & (seconds <= 60)

    energy_kwh = (
        df.loc[valid, "power"] * seconds[valid]
    ).sum() / 3_600_000

    return {
        "readings": int(len(df)),
        "energy_kwh": round(float(energy_kwh), 6),
        "start": str(df["timestamp"].iloc[0]),
        "end": str(df["timestamp"].iloc[-1]),
    }
