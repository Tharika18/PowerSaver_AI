# PowerSaver AI — redesigned source package

## Included changes
- Premium dark-emerald visual refresh with larger typography and responsive layouts.
- Full first-screen landing hero; feature and information sections remain scrollable below it.
- Redesigned login/register experience with animated ambient background, glowing focus states, password visibility control, and responsive layout.
- Footer remains in the shared page layout below the page content.
- Global application styling for cards, forms, tables, buttons, navigation and alerts.
- Conservative AI dataset validation: training now requires a real non-negative electricity-consumption column measured in kWh.
- Training writes an `active_model.json` manifest so prediction uses the model selected by validation metrics.
- Prediction no longer silently falls back to a rolling-average value when no trained model exists.

## Important before replacing files
1. Keep a backup of your current `PowerSaver_AI` folder.
2. This ZIP intentionally does not include `.env`, `venv/`, Python cache files, uploaded bills, or trained model files.
3. Keep your existing `.env` file in your local project. Do not overwrite it with this ZIP.
4. Use your existing virtual environment or recreate it from `requirements.txt`.
5. The ZIP does not contain your external datasets. The configured dataset directory is `~/Downloads/PowerSaver_Datasets`.
6. The uploaded ZIP did not contain a trained model artifact or a project dataset, so a real model has not been trained by this package.

## AI training data requirement
The training pipeline requires a genuine monthly electricity consumption target in kWh, for example a column named `Units_kWh`, `Consumption_kWh`, `Electricity_Consumption_kWh`, or `kWh`.
A bill amount (₹), `MonthlyHours`, or `TariffRate` is not actual kWh and will be rejected rather than converted into fabricated consumption.
After placing a verified dataset in the configured dataset directory, log in as admin and use **Train on Dataset**. Confirm the model metrics and saved files before using predictions.

## Local run
Activate your existing virtual environment, install requirements if needed, ensure MySQL/XAMPP is running and your existing `.env` points to the correct database, then run:
`python app.py`

Open:
`http://127.0.0.1:5000/`

## Verification performed on this package
- All Python source files compiled successfully.
- All Jinja templates parsed successfully.
- All template `url_for(...)` endpoints were found in the Flask route declarations.
- AI training and prediction were smoke-tested with a temporary generated kWh time series only. This is a code-path test, not a result from your real household dataset.
- Database-backed end-to-end testing still requires your local MySQL database and credentials.
