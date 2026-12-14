import os
import sys
import json
import math
import shutil
import subprocess
from pathlib import Path
from datetime import datetime

BASE = Path(__file__).resolve().parent.parent
MODEL_ROOT = BASE / "trained_models"
STAGING = MODEL_ROOT / "staging"
BACKUP_ROOT = MODEL_ROOT / "backups"

SCRIPTS = {
    "Appliance AI": BASE / "ai_engine" / "train_appliance.py",
    "Bill Amount AI": BASE / "ai_engine" / "train_bill_amount.py",
}

def validate_model(folder, manifest_name):
    folder = Path(folder)
    manifest_path = folder / manifest_name
    metrics_path = folder / "metrics.json"

    if not manifest_path.is_file() or not metrics_path.is_file():
        raise RuntimeError(f"Missing manifest or metrics in {folder}")

    manifest = json.loads(manifest_path.read_text())
    metrics = json.loads(metrics_path.read_text())
    best = manifest.get("active_model")

    if not best or best not in metrics:
        raise RuntimeError(f"Invalid active model in {folder}")

    model_file = folder / f"{best}.joblib"
    if not model_file.is_file() or model_file.stat().st_size == 0:
        raise RuntimeError(f"Missing or empty model file: {model_file}")

    for key in ("mae", "rmse"):
        value = metrics[best].get(key)
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
        ):
            raise RuntimeError(f"Invalid {key} metric in {folder}")

    print(f"Validated {folder.name}: {best}", flush=True)

def main():
    STAGING.mkdir(parents=True, exist_ok=True)
    BACKUP_ROOT.mkdir(parents=True, exist_ok=True)

    appliance_stage = STAGING / "appliance"
    bill_stage = STAGING / "bill_amount"

    for folder in (appliance_stage, bill_stage):
        if folder.exists():
            shutil.rmtree(folder)
        folder.mkdir(parents=True)

    env = os.environ.copy()

    for name, script, output in (
        ("Appliance AI", SCRIPTS["Appliance AI"], appliance_stage),
        ("Bill Amount AI", SCRIPTS["Bill Amount AI"], bill_stage),
    ):
        print(f"\nStarting {name} training...", flush=True)
        env["POWERSAVER_MODEL_OUTPUT_DIR"] = str(output)

        result = subprocess.run(
            [sys.executable, str(script)],
            cwd=str(BASE),
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT
        )

        print(result.stdout, flush=True)

        if result.returncode != 0:
            raise RuntimeError(f"{name} training failed. Existing active models were not changed.")

    validate_model(appliance_stage, "appliance_active_model.json")
    validate_model(bill_stage, "bill_amount_active_model.json")

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup = BACKUP_ROOT / timestamp
    backup.mkdir(parents=True, exist_ok=True)

    replacements = [
        (appliance_stage, MODEL_ROOT / "appliance"),
        (bill_stage, MODEL_ROOT / "bill_amount"),
    ]

    moved_old = []
    installed_new = []

    try:
        for stage, active in replacements:
            if active.exists():
                saved = backup / active.name
                shutil.move(str(active), str(saved))
                moved_old.append((saved, active))

            shutil.move(str(stage), str(active))
            installed_new.append(active)

    except Exception:
        for active in reversed(installed_new):
            if active.exists():
                shutil.rmtree(active)

        for saved, active in reversed(moved_old):
            if saved.exists():
                shutil.move(str(saved), str(active))

        raise

    print("\n======================================", flush=True)
    print("ALL MODEL TRAINING COMPLETED SUCCESSFULLY", flush=True)
    print(f"Previous models backed up at: {backup}", flush=True)
    print("Both active model folders have been updated.", flush=True)
    print("======================================", flush=True)

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"\nTRAINING FAILED: {exc}", file=sys.stderr, flush=True)
        sys.exit(1)
