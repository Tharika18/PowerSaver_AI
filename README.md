# PowerSaver AI
### Intelligent Household Electricity Management

PowerSaver AI is a web-based application designed to help households understand electricity consumption, estimate electricity bills, and monitor appliance-wise energy usage.

## Features

- Household electricity management dashboard
- Monthly electricity bill prediction
- Appliance-wise energy consumption analysis
- Electricity bill PDF upload and processing
- Energy usage visualizations and reports
- Dataset-based model training
- Tamil Nadu domestic tariff estimation

## Technology Stack

- **Backend:** Python, Flask
- **Frontend:** HTML, CSS, JavaScript, Bootstrap
- **Database:** MySQL
- **Machine Learning:** Pandas, NumPy, Scikit-learn, Joblib
- **Development Environment:** VS Code, XAMPP

## Project Structure

- `app.py` – Flask application
- `config.py` – Application configuration
- `schema.sql` – MySQL database schema
- `ai_engine/` – Data processing, training and prediction modules
- `templates/` – HTML templates
- `static/` – CSS, JavaScript and images
- `trained_models/` – Local model artifacts and training information
- `uploads/` – Local uploaded documents

## Requirements

- Python 3.11 or compatible version
- MySQL
- XAMPP (or another MySQL server)
- pip

## Local Installation

1. Clone the repository:

   ```bash
   git clone https://github.com/Tharika18/PowerSaver_AI.git
   cd PowerSaver_AI
   ```

2. Create and activate a virtual environment:

   ```bash
   python3 -m venv venv
   source venv/bin/activate
   ```

3. Install dependencies:

   ```bash
   pip install -r requirements.txt
   ```

4. Create your local environment file:

   ```bash
   cp .env.example .env
   ```

5. Update `.env` with your local MySQL credentials and configuration.

6. Start MySQL using XAMPP or your MySQL service. Create a database named `powersaver_ai` and import `schema.sql` using phpMyAdmin or the MySQL command line.

7. Start the application:

   ```bash
   python app.py
   ```

8. Open:

   http://127.0.0.1:5000/

## Dataset and Model Training

The original training datasets are external to this repository. Configure `DATASET_DIR` in `.env` to point to your local dataset directory.

The training pipeline requires genuine electricity consumption data measured in kWh. Examples of acceptable target columns include `Units_kWh`, `Consumption_kWh`, `Electricity_Consumption_kWh`, and `kWh`.

A bill amount in rupees, monthly hours, or tariff rate is not a substitute for actual kWh consumption.

Generated model binaries and training datasets are excluded from this Git repository. Follow the application's training workflow after providing a verified dataset.

## Privacy and Repository Contents

This repository does not include personal electricity bills, uploaded documents, private environment files, local datasets, virtual environments, or generated model binaries.

Create your own `.env` file locally. Never publish passwords, API keys, or personal electricity bills.

## Verification Notes

Python source compilation, Jinja template parsing, route reference checks, and limited AI training/prediction smoke tests were performed on the redesigned source package.

These checks do not represent a complete end-to-end test against every local database, dataset, or deployment environment.

## Project

**PowerSaver AI – Intelligent Household Electricity Management**
