import os
import subprocess
import sys
import threading
import io
import json
import re
import secrets
import datetime as dt
from functools import wraps

import mysql.connector
from mysql.connector import pooling
from flask import (Flask, render_template, request, redirect, url_for, session,
                   flash, jsonify, send_file, abort, g)
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from itsdangerous import URLSafeTimedSerializer

from config import Config
from ai_engine import data_processing, train_model, prediction as ai_pred

try:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    HAVE_REPORTLAB = True
except Exception:
    HAVE_REPORTLAB = False

try:
    import cv2
    import pytesseract
    HAVE_OCR = True
except Exception:
    HAVE_OCR = False


# ---------- App + DB ----------
app = Flask(__name__)
app.config.from_object(Config)
app.secret_key = Config.SECRET_KEY

_pool = pooling.MySQLConnectionPool(
    pool_name="powersaver_pool",
    pool_size=5,
    host=Config.MYSQL_HOST,
    user=Config.MYSQL_USER,
    password=Config.MYSQL_PASSWORD,
    database=Config.MYSQL_DATABASE,
    charset="utf8mb4",
    autocommit=False,
)

def get_db():
    if "db" not in g:
        g.db = _pool.get_connection()
    return g.db

@app.teardown_appcontext
def close_db(exc):
    db = g.pop("db", None)
    if db is not None:
        try: db.close()
        except Exception: pass


def q(sql, params=None, fetch="all"):
    conn = get_db()
    cur = conn.cursor(dictionary=True)
    cur.execute(sql, params or ())
    if fetch == "all":
        rows = cur.fetchall()
    elif fetch == "one":
        rows = cur.fetchone()
    else:
        rows = None
    conn.commit() if fetch == "none" else None
    cur.close()
    return rows

def q_commit(sql, params=None):
    conn = get_db()
    cur = conn.cursor()
    cur.execute(sql, params or ())
    conn.commit()
    last = cur.lastrowid
    cur.close()
    return last

def log_action(action, details=""):
    try:
        q_commit(
            "INSERT INTO activity_logs (user_id, action, details, ip_address) VALUES (%s,%s,%s,%s)",
            (session.get("user_id"), action, details[:500], request.remote_addr or ""),
        )
    except Exception:
        pass


# ---------- Security helpers ----------
serializer = URLSafeTimedSerializer(Config.SECRET_KEY, salt="csrf")

def generate_csrf():
    tok = session.get("_csrf")
    if not tok:
        tok = secrets.token_urlsafe(32)
        session["_csrf"] = tok
    return tok

def validate_csrf():
    tok = request.form.get("_csrf") or request.headers.get("X-CSRF-Token")
    if not tok or tok != session.get("_csrf"):
        abort(400, "Invalid CSRF token")

app.jinja_env.globals["csrf_token"] = generate_csrf

@app.before_request
def csrf_guard():
    if request.method in ("POST", "PUT", "DELETE", "PATCH"):
        # allow api endpoints to require csrf too
        if request.endpoint in {"static"}:
            return
        validate_csrf()


def login_required(f):
    @wraps(f)
    def wrapper(*a, **kw):
        if not session.get("user_id"):
            flash("Please log in to continue.", "warning")
            return redirect(url_for("login"))
        return f(*a, **kw)
    return wrapper

def admin_required(f):
    @wraps(f)
    def wrapper(*a, **kw):
        if not session.get("user_id"):
            flash("Please log in as admin.", "warning")
            return redirect(url_for("login"))
        if session.get("role") != "admin":
            abort(403)
        return f(*a, **kw)
    return wrapper


# ---------- Admin seeding ----------
def ensure_admin():
    try:
        row = q("SELECT id, password_hash FROM users WHERE role='admin' LIMIT 1", fetch="one")
        if not row:
            q_commit(
                "INSERT INTO users (name,email,password_hash,role) VALUES (%s,%s,%s,'admin')",
                ("Administrator", "admin@powersaver.ai", generate_password_hash("Admin@123")),
            )
        elif row["password_hash"].startswith("scrypt:32768:8:1$PLACEHOLDER"):
            q_commit("UPDATE users SET password_hash=%s WHERE id=%s",
                     (generate_password_hash("Admin@123"), row["id"]))
    except Exception as e:
        print("[warn] ensure_admin:", e)


# ---------- File helpers ----------
def allowed_file(name):
    return "." in name and name.rsplit(".", 1)[1].lower() in Config.ALLOWED_EXTENSIONS

def save_upload(file_storage):
    os.makedirs(Config.UPLOAD_FOLDER, exist_ok=True)
    fname = secure_filename(file_storage.filename)
    unique = f"{dt.datetime.utcnow().strftime('%Y%m%d%H%M%S')}_{secrets.token_hex(4)}_{fname}"
    path = os.path.join(Config.UPLOAD_FOLDER, unique)
    file_storage.save(path)
    return unique, path


# ---------- Routes: Public ----------
@app.route("/")
def index():
    if session.get("user_id"):
        return redirect(url_for("dashboard"))
    return render_template("index.html")


@app.route("/auth", methods=["GET", "POST"])
def auth():
    mode = request.args.get("mode", "login")
    if request.method == "POST":
        form_mode = request.form.get("mode", "login")
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""

        if form_mode == "register":
            name = (request.form.get("name") or "").strip()
            if not name or not email or len(password) < 8:
                flash("Name, valid email and password (8+ chars) required.", "danger")
                return redirect(url_for("auth", mode="register"))
            if not re.match(r"[^@]+@[^@]+\.[^@]+", email):
                flash("Please enter a valid email.", "danger")
                return redirect(url_for("auth", mode="register"))
            if q("SELECT id FROM users WHERE email=%s", (email,), fetch="one"):
                flash("Email already registered.", "danger")
                return redirect(url_for("auth", mode="register"))
            uid = q_commit(
                "INSERT INTO users (name,email,password_hash,role) VALUES (%s,%s,%s,'user')",
                (name, email, generate_password_hash(password)),
            )
            q_commit("INSERT INTO user_preferences (user_id) VALUES (%s)", (uid,))
            log_action("register", email)
            flash("Account created. Please log in.", "success")
            return redirect(url_for("login"))

        # login
        user = q("SELECT * FROM users WHERE email=%s", (email,), fetch="one")
        if not user or not check_password_hash(user["password_hash"], password):
            flash("Invalid email or password.", "danger")
            return redirect(url_for("login"))
        if not user["is_active"]:
            flash("Account is disabled.", "danger")
            return redirect(url_for("login"))
        session.permanent = True
        session["user_id"] = user["id"]
        session["role"] = user["role"]
        session["name"] = user["name"]
        q_commit("UPDATE users SET last_login=NOW() WHERE id=%s", (user["id"],))
        log_action("login", email)
        return redirect(url_for("admin_dashboard" if user["role"] == "admin" else "dashboard"))

    return render_template("auth.html", mode=mode)


@app.route("/login")
def login():
    return redirect(url_for("auth", mode="login"))


@app.route("/logout")
def logout():
    log_action("logout")
    session.clear()
    flash("Logged out.", "info")
    return redirect(url_for("index"))


# ---------- Dashboard (user) ----------
@app.route("/dashboard")
@login_required
def dashboard():
    uid = session["user_id"]
    bills = q("SELECT * FROM electricity_bills WHERE user_id=%s ORDER BY billing_year DESC, billing_month DESC",
              (uid,), fetch="all")
    appliances = q("SELECT * FROM appliances WHERE user_id=%s", (uid,), fetch="all")
    preds = q("SELECT * FROM predictions WHERE user_id=%s ORDER BY id DESC LIMIT 1", (uid,), fetch="one")
    recs = q("SELECT * FROM recommendations WHERE user_id=%s AND is_dismissed=0 ORDER BY FIELD(priority,'high','medium','low'), id DESC LIMIT 5",
             (uid,), fetch="all")
    notifs = q("SELECT * FROM notifications WHERE user_id=%s ORDER BY id DESC LIMIT 5", (uid,), fetch="all")

    monthly_units = 0.0
    current_bill = 0.0
    if bills:
        last = bills[0]
        monthly_units = float(last["units_kwh"])
        current_bill = float(last["amount_rs"])

    total_appliances = sum(a["quantity"] for a in appliances) if appliances else 0
    potential_savings = sum(float(r["estimated_saving_kwh"] or 0) for r in recs) if recs else 0.0

    # Chart data
    chart_labels = [f"{b['billing_month']:02d}/{b['billing_year']}" for b in reversed(bills)]
    chart_units = [float(b["units_kwh"]) for b in reversed(bills)]
    chart_amounts = [float(b["amount_rs"]) for b in reversed(bills)]

    # Appliance pie
    appl_labels, appl_vals = [], []
    for a in appliances:
        kwh = float(a["wattage"]) * float(a["quantity"]) * float(a["daily_hours"]) * float(a["monthly_days"]) / 1000
        appl_labels.append(a["name"])
        appl_vals.append(round(float(kwh), 2))

    return render_template("user_dashboard.html",
        bills=bills, appliances=appliances, pred=preds, recs=recs, notifs=notifs,
        monthly_units=monthly_units, current_bill=current_bill,
        total_appliances=total_appliances, potential_savings=potential_savings,
        chart_labels=chart_labels, chart_units=chart_units, chart_amounts=chart_amounts,
        appl_labels=appl_labels, appl_vals=appl_vals)


# ---------- Bills ----------
@app.route("/bills", methods=["GET", "POST"])
@login_required
def bills():
    uid = session["user_id"]
    if request.method == "POST":
        try:
            m = int(request.form["billing_month"]); y = int(request.form["billing_year"])
            u = float(request.form["units_kwh"]); a = float(request.form["amount_rs"])
        except (KeyError, ValueError):
            flash("Invalid bill values.", "danger")
            return redirect(url_for("bills"))
        if not (1 <= m <= 12 and 2000 <= y <= 2100):
            flash("Invalid month/year.", "danger")
            return redirect(url_for("bills"))
        try:
            previous_bill = q(
                """SELECT units_kwh, billing_month, billing_year
                   FROM electricity_bills
                   WHERE user_id=%s
                     AND (billing_year < %s OR
                         (billing_year=%s AND billing_month < %s))
                   ORDER BY billing_year DESC, billing_month DESC
                   LIMIT 1""",
                (uid, y, y, m), fetch="one"
            )

            q_commit("""INSERT INTO electricity_bills
                (user_id,billing_month,billing_year,units_kwh,amount_rs,source,notes)
                VALUES (%s,%s,%s,%s,%s,'manual',%s)""",
                (uid, m, y, u, a, request.form.get("notes", "")[:255]))

            if previous_bill:
                old_units = float(previous_bill["units_kwh"])
                change = ((u - old_units) / old_units * 100) if old_units > 0 else 0
                month_name = dt.date(y, m, 1).strftime("%B %Y")
                previous_name = dt.date(
                    int(previous_bill["billing_year"]),
                    int(previous_bill["billing_month"]), 1
                ).strftime("%B %Y")

                if change >= 10:
                    title = "High Usage Alert"
                    kind = "danger"
                    message = (
                        f"{month_name}: {u:.2f} units, increased by "
                        f"{change:.1f}% compared with {previous_name} "
                        f"({old_units:.2f} units). Check appliance usage."
                    )
                elif change <= -10:
                    title = "Low Usage Update"
                    kind = "success"
                    message = (
                        f"{month_name}: {u:.2f} units, decreased by "
                        f"{abs(change):.1f}% compared with {previous_name} "
                        f"({old_units:.2f} units). Good energy saving!"
                    )
                else:
                    title = "Normal Usage Update"
                    kind = "info"
                    message = (
                        f"{month_name}: {u:.2f} units. Usage changed by "
                        f"{change:+.1f}% compared with {previous_name} "
                        f"({old_units:.2f} units)."
                    )
                _create_notification(uid, title, message, kind)

            log_action("add_bill", f"{m}/{y} {u}kWh")
            flash("Bill saved.", "success")
        except mysql.connector.IntegrityError:
            flash("A bill for this month already exists.", "warning")
        return redirect(url_for("bills"))

    rows = q("SELECT * FROM electricity_bills WHERE user_id=%s ORDER BY billing_year DESC, billing_month DESC",
             (uid,), fetch="all")
    return render_template("bills.html", bills=rows)


@app.route("/bills/<int:bill_id>/notes", methods=["POST"])
@login_required
def edit_bill_notes(bill_id):
    uid = session["user_id"]
    row = q(
        "SELECT id FROM electricity_bills WHERE id=%s AND user_id=%s",
        (bill_id, uid), fetch="one"
    )
    if not row:
        abort(404)

    notes = request.form.get("notes", "").strip()[:255]
    q_commit(
        "UPDATE electricity_bills SET notes=%s WHERE id=%s AND user_id=%s",
        (notes, bill_id, uid)
    )
    log_action("edit_bill_notes", str(bill_id))
    flash("Bill notes updated.", "success")
    return redirect(url_for("bills"))


@app.route("/bills/<int:bill_id>/edit", methods=["POST"])
@login_required
def edit_bill(bill_id):
    uid = session["user_id"]
    row = q("SELECT * FROM electricity_bills WHERE id=%s AND user_id=%s", (bill_id, uid), fetch="one")
    if not row:
        abort(404)
    try:
        u = float(request.form["units_kwh"]); a = float(request.form["amount_rs"])
    except (KeyError, ValueError):
        flash("Invalid values.", "danger")
        return redirect(url_for("bills"))
    q_commit("UPDATE electricity_bills SET units_kwh=%s, amount_rs=%s WHERE id=%s AND user_id=%s",
             (u, a, bill_id, uid))
    log_action("edit_bill", str(bill_id))
    flash("Bill updated.", "success")
    return redirect(url_for("bills"))


@app.route("/bills/<int:bill_id>/delete", methods=["POST"])
@login_required
def delete_bill(bill_id):
    uid = session["user_id"]
    q_commit("DELETE FROM electricity_bills WHERE id=%s AND user_id=%s", (bill_id, uid))
    log_action("delete_bill", str(bill_id))
    flash("Bill deleted.", "info")
    return redirect(url_for("bills"))



@app.route("/bills/ocr", methods=["POST"])
@login_required
def bills_ocr():
    if "file" not in request.files:
        flash("No file uploaded.", "danger")
        return redirect(url_for("bills"))

    f = request.files["file"]
    if not f.filename or not allowed_file(f.filename):
        flash("Only PNG/JPG/PDF up to 5MB.", "danger")
        return redirect(url_for("bills"))

    unique, path = save_upload(f)
    doc_id = q_commit(
        "INSERT INTO uploaded_documents (user_id,filename,original_name,mime_type) VALUES (%s,%s,%s,%s)",
        (session["user_id"], unique, f.filename, f.mimetype)
    )

    extracted = {"units_kwh": None, "amount_rs": None, "month": None, "year": None}

    try:
        with open(path, "rb") as uploaded_file:
            header = uploaded_file.read(8)

        if header.startswith(b"%PDF-"):
            import fitz
            with fitz.open(path) as pdf:
                text = "\n".join(page.get_text() for page in pdf)

        elif header.startswith(b"\x89PNG") or header.startswith(b"\xff\xd8"):
            if not HAVE_OCR:
                raise RuntimeError("Tesseract OCR is unavailable.")

            pytesseract.pytesseract.tesseract_cmd = Config.TESSERACT_CMD
            img = cv2.imread(path)
            if img is None:
                raise ValueError("Unable to read image.")

            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            gray = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)[1]
            text = pytesseract.image_to_string(gray, config="--psm 4")
        else:
            raise ValueError("Unsupported file format.")

        # TNPDCL invoice: READING row contains final, initial, MF, consumption.
        reading = re.search(
            r"READING\s+([\d,]+(?:\.\d+)?)\s+"
            r"([\d,]+(?:\.\d+)?)\s+"
            r"([\d,]+(?:\.\d+)?)\s+"
            r"([\d,]+(?:\.\d+)?)",
            text, re.I
        )
        if reading:
            extracted["units_kwh"] = float(reading.group(4).replace(",", ""))

        # Prefer the explicit Bill Amount label.
        amount = re.search(
            r"Bill\s*Amount\s*Rs\.?\s*[:\-]?\s*([\d,]+(?:\.\d{1,2})?)",
            text, re.I
        )
        if amount:
            extracted["amount_rs"] = float(amount.group(1).replace(",", ""))

        # Invoice heading contains "Month of October 2026".
        date = re.search(
            r"Month\s+of\s+(January|February|March|April|May|June|July|August|"
            r"September|October|November|December)\s+(20\d{2})",
            text, re.I
        )
        if not date:
            date = re.search(
                r"\b(January|February|March|April|May|June|July|August|"
                r"September|October|November|December)\s+(20\d{2})\b",
                text, re.I
            )

        if date:
            import calendar
            extracted["month"] = list(calendar.month_name).index(date.group(1).capitalize())
            extracted["year"] = int(date.group(2))

        if all(value is None for value in extracted.values()):
            extracted["error"] = "No bill details detected. Please enter them manually."

    except Exception as exc:
        extracted["error"] = str(exc)

    q_commit(
        "UPDATE uploaded_documents SET extracted_json=%s WHERE id=%s AND user_id=%s",
        (json.dumps(extracted), doc_id, session["user_id"])
    )
    log_action("ocr_scan", unique)

    if extracted.get("error"):
        flash("Some bill details could not be extracted. Please verify manually.", "warning")
    else:
        flash("Bill extraction complete. Verify the values before saving.", "success")

    return render_template(
        "bills.html",
        bills=q(
            "SELECT * FROM electricity_bills WHERE user_id=%s ORDER BY billing_year DESC, billing_month DESC",
            (session["user_id"],), fetch="all"
        ),
        ocr_result=extracted
    )



def _create_notification(uid, title, message, notification_type="info"):
    """Create a user-scoped notification without duplicating an unread alert."""
    existing = q(
        """SELECT id FROM notifications
           WHERE user_id=%s AND title=%s AND message=%s
             AND type=%s AND is_read=0
           ORDER BY id DESC LIMIT 1""",
        (uid, title, message, notification_type), fetch="one"
    )
    if existing:
        return False

    q_commit(
        """INSERT INTO notifications (user_id,title,message,type,is_read)
           VALUES (%s,%s,%s,%s,0)""",
        (uid, title, message, notification_type)
    )
    return True


def _save_appliance_usage(uid, aid, wattage, quantity, daily_hours, monthly_days):
    """Save this appliance's estimated usage for the current calendar month."""
    today = dt.date.today()
    estimated_kwh = (
        float(wattage) * int(quantity) * float(daily_hours) * int(monthly_days) / 1000
    )
    existing = q(
        """SELECT id FROM appliance_usage
           WHERE user_id=%s AND appliance_id=%s
             AND usage_month=%s AND usage_year=%s
           ORDER BY id DESC LIMIT 1""",
        (uid, aid, today.month, today.year), fetch="one"
    )
    if existing:
        q_commit(
            "UPDATE appliance_usage SET estimated_kwh=%s WHERE id=%s AND user_id=%s",
            (round(estimated_kwh, 2), existing["id"], uid)
        )
    else:
        q_commit(
            """INSERT INTO appliance_usage
               (appliance_id,user_id,usage_month,usage_year,estimated_kwh)
               VALUES (%s,%s,%s,%s,%s)""",
            (aid, uid, today.month, today.year, round(estimated_kwh, 2))
        )


# ---------- Appliances ----------
@app.route("/appliances", methods=["GET", "POST"])
@login_required
def appliances():
    uid = session["user_id"]
    if request.method == "POST":
        try:
            name = request.form["name"].strip()
            cat = request.form["category"].strip()
            watt = float(request.form["wattage"])
            qty = int(request.form["quantity"])
            hours = float(request.form["daily_hours"])
            days = int(request.form["monthly_days"])
            if (watt <= 0 or qty <= 0 or not 0 < hours <= 24
                    or not 1 <= days <= 31 or not name or not cat):
                raise ValueError
        except (KeyError, ValueError):
            flash("Invalid appliance values.", "danger")
            return redirect(url_for("appliances"))
        q_commit("""INSERT INTO appliances
            (user_id,name,category,wattage,quantity,daily_hours,monthly_days)
            VALUES (%s,%s,%s,%s,%s,%s,%s)""",
            (uid, name, cat, watt, qty, hours, days))
        saved = q(
            "SELECT id FROM appliances WHERE user_id=%s ORDER BY id DESC LIMIT 1",
            (uid,), fetch="one"
        )
        if saved:
            _save_appliance_usage(uid, saved["id"], watt, qty, hours, days)
        log_action("add_appliance", name)
        _create_notification(
            uid, "Appliance added",
            f"{name} was added to your appliance list. Its consumption is an estimate based on your saved usage details.",
            "success"
        )
        flash("Appliance added.", "success")
        return redirect(url_for("appliances"))

    rows = q("SELECT * FROM appliances WHERE user_id=%s ORDER BY id DESC", (uid,), fetch="all")
    enriched = []
    for a in rows:
        kwh = a["wattage"] * a["quantity"] * a["daily_hours"] * a["monthly_days"] / 1000
        enriched.append({**a, "kwh": round(float(kwh), 2)})
    enriched.sort(key=lambda x: x["kwh"], reverse=True)
    return render_template("appliances.html", appliances=enriched)


@app.route("/appliances/<int:aid>/edit", methods=["POST"])
@login_required
def edit_appliance(aid):
    uid = session["user_id"]
    if not q("SELECT id FROM appliances WHERE id=%s AND user_id=%s", (aid, uid), fetch="one"):
        abort(404)
    try:
        q_commit("""UPDATE appliances SET name=%s, category=%s, wattage=%s, quantity=%s,
                    daily_hours=%s, monthly_days=%s WHERE id=%s AND user_id=%s""",
            (request.form["name"], request.form["category"], float(request.form["wattage"]),
             int(request.form["quantity"]), float(request.form["daily_hours"]),
             int(request.form["monthly_days"]), aid, uid))
        updated = q(
            "SELECT wattage,quantity,daily_hours,monthly_days FROM appliances WHERE id=%s AND user_id=%s",
            (aid, uid), fetch="one"
        )
        if updated:
            _save_appliance_usage(
                uid, aid, updated["wattage"], updated["quantity"],
                updated["daily_hours"], updated["monthly_days"]
            )
    except (KeyError, ValueError):
        flash("Invalid values.", "danger"); return redirect(url_for("appliances"))
    log_action("edit_appliance", str(aid))
    _create_notification(
        uid, "Appliance updated",
        "Your appliance details and estimated consumption were updated.",
        "info"
    )
    flash("Appliance updated.", "success")
    return redirect(url_for("appliances"))


@app.route("/appliances/<int:aid>/delete", methods=["POST"])
@login_required
def delete_appliance(aid):
    uid = session["user_id"]
    q_commit("DELETE FROM appliance_usage WHERE appliance_id=%s AND user_id=%s", (aid, uid))
    q_commit("DELETE FROM appliances WHERE id=%s AND user_id=%s", (aid, uid))
    log_action("delete_appliance", str(aid))
    flash("Appliance removed.", "info")
    return redirect(url_for("appliances"))


# ---------- Analytics + AI ----------
@app.route("/analytics")
@login_required
def analytics():
    uid = session["user_id"]
    bills = q("SELECT * FROM electricity_bills WHERE user_id=%s ORDER BY billing_year, billing_month",
              (uid,), fetch="all")
    return render_template("analytics.html", bills=bills)


@app.route("/ai", methods=["GET", "POST"])
@login_required
def ai_features():
    uid = session["user_id"]

    bills = q(
        "SELECT * FROM electricity_bills WHERE user_id=%s ORDER BY billing_year, billing_month",
        (uid,), fetch="all"
    )
    appliances = q(
        "SELECT * FROM appliances WHERE user_id=%s",
        (uid,), fetch="all"
    )
    recommendations = q(
        "SELECT * FROM recommendations WHERE user_id=%s AND is_dismissed=0 ORDER BY FIELD(priority,'high','medium','low')",
        (uid,), fetch="all"
    )

    prediction_result = None

    if request.method == "POST":
        action = request.form.get("action")

        if action == "predict":
            period_choice = request.form.get("prediction_period", "this_month")
            offsets = {
                "this_month": [0],
                "next_month": [1],
                "next_two_months": [1, 2],
            }.get(period_choice, [0])

            today = dt.date.today()
            target_periods = []
            for offset in offsets:
                month_index = today.month - 1 + offset
                target_periods.append((
                    (month_index % 12) + 1,
                    today.year + (month_index // 12)
                ))

            prediction_result = ai_pred.forecast_periods(bills, target_periods)

            if prediction_result.get("status") == "success":
                saved_periods = []
                for forecast in prediction_result["forecasts"]:
                    month = forecast["target_month"]
                    year = forecast["target_year"]
                    units_value = forecast["predicted_units"]
                    amount_value = forecast["predicted_amount"]
                    note = (
                        prediction_result["note"]
                        + f" Forecast period: {month:02d}/{year}."
                        + f" Seasonal adjustment used: {forecast['seasonal_used']}."
                        + f" Confidence: {forecast['confidence']}."
                    )

                    existing = q(
                        """SELECT id FROM predictions
                           WHERE user_id=%s AND target_month=%s AND target_year=%s
                           ORDER BY id DESC LIMIT 1""",
                        (uid, month, year), fetch="one"
                    )

                    values = (units_value, amount_value, None, note)
                    if existing:
                        q_commit(
                            """UPDATE predictions
                               SET predicted_units=%s, predicted_amount=%s,
                                   model_version_id=%s, confidence_note=%s
                               WHERE id=%s AND user_id=%s""",
                            values + (existing["id"], uid)
                        )
                    else:
                        q_commit(
                            """INSERT INTO predictions
                               (user_id,target_month,target_year,predicted_units,
                                predicted_amount,model_version_id,confidence_note)
                               VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                            (uid, month, year, units_value, amount_value, None, note)
                        )

                    saved_periods.append(f"{month:02d}/{year}")

                first = prediction_result["forecasts"][0]
                prediction_result.update({
                    "predicted_units": first["predicted_units"],
                    "predicted_amount": first["predicted_amount"],
                    "target_month": first["target_month"],
                    "target_year": first["target_year"],
                    "target_periods": [
                        (f["target_month"], f["target_year"])
                        for f in prediction_result["forecasts"]
                    ],
                    "period_choice": period_choice,
                })

                _create_notification(
                    uid,
                    "Electricity prediction ready",
                    "Your separate monthly forecasts have been saved for "
                    + ", ".join(saved_periods) + ".",
                    "success"
                )
                flash("Monthly forecasts generated and saved.", "success")
            else:
                flash(
                    prediction_result.get("message")
                    or "Unable to generate a forecast.",
                    "warning"
                )

        elif action == "generate_recommendations":
            _generate_recommendations(uid, appliances)
            flash("Smart recommendations refreshed.", "success")
            recommendations = q(
                "SELECT * FROM recommendations WHERE user_id=%s AND is_dismissed=0 ORDER BY FIELD(priority,'high','medium','low')",
                (uid,), fetch="all"
            )

    predictions = q(
        """SELECT * FROM predictions
           WHERE user_id=%s
           ORDER BY target_year DESC, target_month DESC, id DESC""",
        (uid,), fetch="all"
    )

    return render_template(
        "ai_features.html",
        bills=bills,
        appliances=appliances,
        recommendations=recommendations,
        predictions=predictions,
        prediction_result=prediction_result
    )


def _generate_recommendations(uid, appliances):
    if not appliances:
        return

    scored = []
    for a in appliances:
        kwh = (
            float(a["wattage"]) * float(a["quantity"])
            * float(a["daily_hours"]) * float(a["monthly_days"]) / 1000
        )
        scored.append((a, kwh))

    scored.sort(key=lambda x: x[1], reverse=True)
    total = sum(item[1] for item in scored) or 1.0

    for a, kwh in scored[:5]:
        share = kwh / total
        savings_kwh = kwh * 0.2
        priority = "high" if share > 0.3 else ("medium" if share > 0.15 else "low")
        title = f"Optimize {a['name']}"
        desc = (
            f"{a['name']} contributes approximately {share*100:.1f}% "
            f"of your estimated appliance usage. Reducing daily usage "
            f"by 20% could save around {savings_kwh:.1f} kWh/month. "
        )

        existing = q(
            """SELECT id FROM recommendations
               WHERE user_id=%s AND appliance_id=%s
               AND title=%s AND is_dismissed=0
               ORDER BY id DESC LIMIT 1""",
            (uid, a["id"], title), fetch="one"
        )

        if existing:
            q_commit(
                """UPDATE recommendations
                   SET description=%s, estimated_saving_kwh=%s,
                       estimated_saving_rs=0, priority=%s
                   WHERE id=%s AND user_id=%s""",
                (desc, round(savings_kwh, 2),
                 priority, existing["id"], uid)
            )
        else:
            q_commit(
                """INSERT INTO recommendations
                   (user_id, appliance_id, title, description,
                    estimated_saving_kwh, estimated_saving_rs, priority)
                   VALUES (%s,%s,%s,%s,%s,0,%s)""",
                (uid, a["id"], title, desc, round(savings_kwh, 2), priority)
            )


@app.route("/simulate", methods=["POST"])
@login_required
def simulate():
    uid = session["user_id"]
    appliances = q(
        "SELECT * FROM appliances WHERE user_id=%s",
        (uid,), fetch="all"
    )

    owned = {int(a["id"]): a for a in appliances}
    overrides = {}

    for key, value in request.form.items():
        if not key.startswith("hours_"):
            continue
        try:
            appliance_id = int(key.split("_", 1)[1])
            hours = float(value)
        except (ValueError, TypeError):
            return jsonify({"error": "Invalid appliance or usage value."}), 400

        if appliance_id not in owned or not 0 <= hours <= 24:
            return jsonify({"error": "Daily appliance hours must be between 0 and 24."}), 400

        overrides[appliance_id] = hours

    current_total = 0.0
    new_total = 0.0
    detail = []

    for a in appliances:
        base_hours = float(a["daily_hours"])
        new_hours = overrides.get(int(a["id"]), base_hours)
        wattage = float(a["wattage"])
        quantity = int(a["quantity"])
        days = float(a["monthly_days"])

        current_kwh = wattage * quantity * base_hours * days / 1000
        new_kwh = wattage * quantity * new_hours * days / 1000

        current_total += current_kwh
        new_total += new_kwh

        detail.append({
            "name": a["name"],
            "base": round(current_kwh, 2),
            "new": round(new_kwh, 2),
            "base_hours": base_hours,
            "new_hours": new_hours
        })

    from ai_engine.prediction import estimate_tn_domestic_amount

    # Appliance usage is calculated monthly; tariff slabs apply to
    # the household's bi-monthly billing period.
    current_bimonthly = current_total * 2
    new_bimonthly = new_total * 2
    current_bill_estimate = estimate_tn_domestic_amount(current_bimonthly)
    new_bill_estimate = estimate_tn_domestic_amount(new_bimonthly)
    saved_rs = round(max(0.0, current_bill_estimate - new_bill_estimate), 2)

    return jsonify({
        "current_kwh": round(current_total, 2),
        "new_kwh": round(new_total, 2),
        "saved_kwh": round(current_total - new_total, 2),
        "current_bill_estimate": current_bill_estimate,
        "new_bill_estimate": new_bill_estimate,
        "saved_rs": saved_rs,
        "detail": detail,
        "note": "Estimated two-month tariff comparison using the Tamil Nadu LT-IA domestic calculator. Actual EB charges may differ; arrears, adjustments, subsidies and bill-specific entries are not included."
    })


@app.route("/recommendations/<int:rid>/dismiss", methods=["POST"])
@login_required
def dismiss_recommendation(rid):
    q_commit("UPDATE recommendations SET is_dismissed=1 WHERE id=%s AND user_id=%s",
             (rid, session["user_id"]))
    flash("Recommendation dismissed.", "info")
    return redirect(url_for("ai_features"))


# ---------- Notifications ----------
@app.route("/notifications")
@login_required
def notifications():
    uid = session["user_id"]
    rows = q("SELECT * FROM notifications WHERE user_id=%s ORDER BY id DESC", (uid,), fetch="all")
    return render_template("settings.html", notifications=rows, preferences=None, active_tab="notifications")


@app.route("/notifications/<int:nid>/read", methods=["POST"])
@login_required
def read_notification(nid):
    q_commit("UPDATE notifications SET is_read=1 WHERE id=%s AND user_id=%s", (nid, session["user_id"]))
    return redirect(url_for("notifications"))


@app.route("/notifications/read_all", methods=["POST"])
@login_required
def read_all_notifications():
    q_commit("UPDATE notifications SET is_read=1 WHERE user_id=%s", (session["user_id"],))
    flash("All notifications marked read.", "success")
    return redirect(url_for("notifications"))



# ---------- Reports (PDF) ----------
def _build_pdf(title, customer_name, columns, rows, summary):
    """Create a boxed, professional PowerSaver AI PDF report."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import Table, TableStyle
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from datetime import datetime

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    w, h = A4
    left, right = 42, w - 42
    green = colors.HexColor("#176B45")
    dark = colors.HexColor("#123D30")
    pale = colors.HexColor("#EAF5EF")
    border = colors.HexColor("#CBDDD2")
    ink = colors.HexColor("#24352C")
    page = 1

    def draw_header():
        c.setFillColor(dark)
        c.roundRect(left, h - 92, right-left, 76, 10, fill=1, stroke=0)
        c.setFillColor(colors.white)
        c.setFont("Helvetica-Bold", 21)
        c.drawString(left + 18, h - 49, "PowerSaver AI")
        c.setFont("Helvetica", 9)
        c.drawString(left + 18, h - 67, "Intelligent Household Electricity Management")
        c.setFillColor(green)
        c.setFont("Helvetica-Bold", 16)
        c.drawString(left, h - 125, title)
        c.setFillColor(ink)
        c.setFont("Helvetica", 9)
        c.drawRightString(right, h - 125, datetime.now().strftime("%d %b %Y"))
        c.setStrokeColor(border)
        c.line(left, h - 139, right, h - 139)

    def draw_footer():
        c.setStrokeColor(border)
        c.line(left, 38, right, 38)
        c.setFillColor(colors.HexColor("#53665B"))
        c.setFont("Helvetica", 8)
        c.drawString(left, 24, "Generated by PowerSaver AI | Household energy report")
        c.drawRightString(right, 24, f"Page {page}")

    def draw_customer_box(y):
        box_h = 53
        c.setFillColor(pale)
        c.setStrokeColor(border)
        c.roundRect(left, y-box_h, right-left, box_h, 7, fill=1, stroke=1)
        c.setFillColor(green)
        c.setFont("Helvetica-Bold", 9)
        c.drawString(left+12, y-17, "CUSTOMER")
        c.setFillColor(ink)
        c.setFont("Helvetica-Bold", 12)
        name = str(customer_name or "Customer")
        c.drawString(left+12, y-36, name[:65])
        c.setFillColor(green)
        c.setFont("Helvetica-Bold", 9)
        c.drawRightString(right-12, y-17, "REPORT")
        c.setFillColor(ink)
        c.setFont("Helvetica", 10)
        c.drawRightString(right-12, y-36, title[:45])
        return y-box_h-17

    def draw_summary(y):
        gap = 9
        count = max(1, len(summary))
        card_w = (right-left-gap*(count-1))/count
        for i, (label, value) in enumerate(summary):
            x = left+i*(card_w+gap)
            c.setFillColor(colors.white)
            c.setStrokeColor(border)
            c.roundRect(x, y-58, card_w, 58, 7, fill=1, stroke=1)
            c.setFillColor(green)
            c.setFont("Helvetica-Bold", 8)
            c.drawString(x+9, y-17, str(label)[:30])
            c.setFillColor(ink)
            c.setFont("Helvetica-Bold", 11)
            val = str(value)
            while stringWidth(val, "Helvetica-Bold", 11) > card_w-18 and len(val) > 5:
                val = val[:-4] + "..."
            c.drawString(x+9, y-39, val)
        return y-75

    def draw_table(y):
        if not rows:
            c.setFillColor(ink)
            c.setFont("Helvetica", 10)
            c.drawString(left+5, y-15, "No records available for this report.")
            return y-35

        available = right-left
        col_widths = [available/len(columns)]*len(columns)
        data = [columns] + [[str(v) for v in row] for row in rows]
        table = Table(data, colWidths=col_widths, repeatRows=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0,0), (-1,0), dark),
            ("TEXTCOLOR", (0,0), (-1,0), colors.white),
            ("FONTNAME", (0,0), (-1,0), "Helvetica-Bold"),
            ("FONTSIZE", (0,0), (-1,-1), 8),
            ("LEADING", (0,0), (-1,-1), 11),
            ("BACKGROUND", (0,1), (-1,-1), colors.white),
            ("TEXTCOLOR", (0,1), (-1,-1), ink),
            ("GRID", (0,0), (-1,-1), 0.5, border),
            ("VALIGN", (0,0), (-1,-1), "MIDDLE"),
            ("LEFTPADDING", (0,0), (-1,-1), 7),
            ("RIGHTPADDING", (0,0), (-1,-1), 7),
            ("TOPPADDING", (0,0), (-1,-1), 8),
            ("BOTTOMPADDING", (0,0), (-1,-1), 8),
            ("ROWBACKGROUNDS", (0,1), (-1,-1),
             [colors.white, colors.HexColor("#F3F8F5")]),
        ]))
        _, table_h = table.wrapOn(c, available, h)
        if y-table_h < 55:
            return y
        table.drawOn(c, left, y-table_h)
        return y-table_h-15

    draw_header()
    y = draw_customer_box(h-153)
    y = draw_summary(y)
    y = draw_table(y)
    if y == (h-153-53-17-75):
        c.setFillColor(colors.HexColor("#A33B2F"))
        c.setFont("Helvetica", 9)
        c.drawString(left, y-12, "Additional records could not fit on this page.")
    draw_footer()
    c.save()
    buf.seek(0)
    return buf


@app.route("/reports")
@login_required
def reports():
    uid = session["user_id"]
    bills = q("SELECT * FROM electricity_bills WHERE user_id=%s ORDER BY billing_year, billing_month",
              (uid,), fetch="all")
    appliances = q("SELECT * FROM appliances WHERE user_id=%s", (uid,), fetch="all")
    preds = q("SELECT * FROM predictions WHERE user_id=%s ORDER BY id DESC", (uid,), fetch="all")
    return render_template("reports.html", bills=bills, appliances=appliances, preds=preds)


@app.route("/reports/<rtype>.pdf")
@login_required
def report_pdf(rtype):
    if not HAVE_REPORTLAB:
        flash("ReportLab not installed.", "danger")
        return redirect(url_for("reports"))

    uid = session["user_id"]
    customer = session.get("name", "Customer")

    if rtype == "monthly":
        bills = q(
            "SELECT * FROM electricity_bills WHERE user_id=%s "
            "ORDER BY billing_year DESC, billing_month DESC LIMIT 12",
            (uid,), fetch="all"
        )
        rows = [[
            f"{b['billing_month']:02d}/{b['billing_year']}",
            f"{float(b['units_kwh'] or 0):.1f} kWh",
            f"Rs {float(b['amount_rs'] or 0):,.2f}"
        ] for b in bills]
        units = sum(float(b["units_kwh"] or 0) for b in bills)
        amount = sum(float(b["amount_rs"] or 0) for b in bills)
        pdf = _build_pdf(
            "Monthly Bill Report", customer,
            ["Billing Period", "Consumption", "Actual Bill Amount"],
            rows,
            [("Total Units", f"{units:.1f} kWh"),
             ("Total Actual Bills", f"Rs {amount:,.2f}")]
        )
        return _send(pdf, "monthly.pdf")

    if rtype == "yearly":
        bills = q(
            "SELECT billing_year, SUM(units_kwh) u, SUM(amount_rs) a "
            "FROM electricity_bills WHERE user_id=%s GROUP BY billing_year "
            "ORDER BY billing_year DESC",
            (uid,), fetch="all"
        )
        rows = [[
            str(b["billing_year"]),
            f"{float(b['u'] or 0):,.1f} kWh",
            f"Rs {float(b['a'] or 0):,.2f}"
        ] for b in bills]
        units = sum(float(b["u"] or 0) for b in bills)
        amount = sum(float(b["a"] or 0) for b in bills)
        pdf = _build_pdf(
            "Yearly Electricity Summary", customer,
            ["Year", "Total Consumption", "Actual Bill Amount"],
            rows,
            [("Total Units", f"{units:,.1f} kWh"),
             ("Total Actual Bills", f"Rs {amount:,.2f}")]
        )
        return _send(pdf, "yearly.pdf")

    if rtype == "appliances":
        appliances = q(
            "SELECT * FROM appliances WHERE user_id=%s ORDER BY name",
            (uid,), fetch="all"
        )
        rows = []
        total = 0
        for a in appliances:
            kwh = (
                float(a["wattage"] or 0) *
                float(a["quantity"] or 0) *
                float(a["daily_hours"] or 0) *
                float(a["monthly_days"] or 0) / 1000
            )
            total += kwh
            rows.append([
                str(a["name"]), str(a["quantity"]),
                f"{float(a['wattage'] or 0):.0f} W",
                f"{float(a['daily_hours'] or 0):.1f} h",
                f"{kwh:.2f} kWh"
            ])
        pdf = _build_pdf(
            "Appliance Consumption Report", customer,
            ["Appliance", "Qty", "Power", "Hours/Day", "Est. Monthly Usage"],
            rows,
            [("Appliances", str(len(appliances))),
             ("Estimated Usage", f"{total:.2f} kWh/month")]
        )
        return _send(pdf, "appliances.pdf")

    if rtype == "prediction":
        preds = q(
            "SELECT * FROM predictions WHERE user_id=%s ORDER BY id DESC",
            (uid,), fetch="all"
        )
        rows = []
        for item in preds:
            amount = item.get("predicted_amount")
            amount_text = (
                f"Rs {float(amount):,.2f}"
                if amount is not None
                else "Amount unavailable"
            )
            rows.append([
                f"{int(item['target_month']):02d}/{item['target_year']}",
                f"{float(item['predicted_units'] or 0):,.1f} kWh",
                amount_text
            ])
        latest = preds[0] if preds else None
        latest_amount = latest.get("predicted_amount") if latest else None
        summary = [
            ("Latest Estimate",
             f"{float(latest['predicted_units']):,.1f} kWh"
             if latest else "No estimate"),
            ("Estimated EB Amount",
             f"Rs {float(latest_amount):,.2f}"
             if latest_amount is not None else "Unavailable")
        ]
        pdf = _build_pdf(
            "Electricity Prediction Report", customer,
            ["Billing Period", "Predicted Consumption", "Estimated Amount"],
            rows, summary
        )
        return _send(pdf, "prediction.pdf")

    abort(404)


def _send(buf, name):
    return send_file(buf, as_attachment=True, download_name=name, mimetype="application/pdf")


# ---------- Settings/Profile ----------
@app.route("/settings", methods=["GET", "POST"])
@login_required
def settings():
    uid = session["user_id"]
    if request.method == "POST":
        action = request.form.get("action")
        if action == "profile":
            name = (request.form.get("name") or "").strip()
            if name:
                q_commit("UPDATE users SET name=%s WHERE id=%s", (name, uid))
                session["name"] = name
                flash("Profile updated.", "success")
        elif action == "password":
            cur = request.form.get("current_password") or ""
            new = request.form.get("new_password") or ""
            row = q("SELECT password_hash FROM users WHERE id=%s", (uid,), fetch="one")
            if not check_password_hash(row["password_hash"], cur):
                flash("Current password incorrect.", "danger")
            elif len(new) < 8:
                flash("New password too short.", "danger")
            else:
                q_commit("UPDATE users SET password_hash=%s WHERE id=%s",
                         (generate_password_hash(new), uid))
                flash("Password changed.", "success")
        elif action == "prefs":
            q_commit("""INSERT INTO user_preferences (user_id, alert_high_usage, alert_bill_reminder, carbon_factor)
                        VALUES (%s,%s,%s,%s)
                        ON DUPLICATE KEY UPDATE alert_high_usage=%s, alert_bill_reminder=%s, carbon_factor=%s""",
                    (uid,
                     1 if request.form.get("alert_high") else 0,
                     1 if request.form.get("alert_bill") else 0,
                     float(request.form.get("carbon_factor") or 0.82),
                     1 if request.form.get("alert_high") else 0,
                     1 if request.form.get("alert_bill") else 0,
                     float(request.form.get("carbon_factor") or 0.82)))
            flash("Preferences saved.", "success")
        return redirect(url_for("settings"))

    prefs = q("SELECT * FROM user_preferences WHERE user_id=%s", (uid,), fetch="one")
    notifs = q("SELECT * FROM notifications WHERE user_id=%s ORDER BY id DESC LIMIT 20", (uid,), fetch="all")
    return render_template("settings.html", preferences=prefs, notifications=notifs, active_tab="profile")


# ---------- Admin ----------

def load_appliance_ai_status():
    folder = os.path.join(Config.MODEL_FOLDER, "appliance")
    status = {"available": False, "best": None, "mae": None, "rmse": None, "r2": None}
    try:
        with open(os.path.join(folder, "metrics.json"), "r") as f:
            data = json.load(f)
        with open(os.path.join(folder, "appliance_active_model.json"), "r") as f:
            manifest = json.load(f)

        best = manifest.get("active_model")
        metrics = data.get(best, {}) if best else {}

        if best and metrics:
            status.update({
                "available": True,
                "best": best,
                "mae": metrics.get("mae"),
                "rmse": metrics.get("rmse"),
                "r2": metrics.get("r2")
            })
    except (OSError, ValueError, TypeError):
        pass
    return status


@app.route("/admin")
@admin_required
def admin_dashboard():
    users = q("SELECT COUNT(*) c FROM users", fetch="one")["c"]
    active = q("SELECT COUNT(*) c FROM users WHERE is_active=1", fetch="one")["c"]
    bills = q("SELECT COUNT(*) c FROM electricity_bills", fetch="one")["c"]
    appliances = q("SELECT COUNT(*) c FROM appliances", fetch="one")["c"]
    user_list = q("SELECT id,name,email,role,is_active,created_at,last_login FROM users ORDER BY id DESC", fetch="all")
    model_rows = q("SELECT * FROM model_versions ORDER BY id DESC LIMIT 5", fetch="all")
    logs = q("SELECT * FROM activity_logs ORDER BY id DESC LIMIT 20", fetch="all")
    return render_template("admin_dashboard.html",
        users=users, active=active, bills=bills, appliances=appliances,
        user_list=user_list, models=model_rows, logs=logs,
        appliance_ai=load_appliance_ai_status())


@app.route("/admin/users/<int:uid>/toggle", methods=["POST"])
@admin_required
def admin_toggle_user(uid):
    row = q("SELECT role, is_active FROM users WHERE id=%s", (uid,), fetch="one")
    if not row:
        abort(404)
    if row["role"] == "admin":
        flash("Cannot disable another admin.", "warning")
    else:
        q_commit("UPDATE users SET is_active=%s WHERE id=%s", (0 if row["is_active"] else 1, uid))
        flash("User status updated.", "success")
    log_action("admin_toggle_user", str(uid))
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/users/<int:uid>/delete", methods=["POST"])
@admin_required
def admin_delete_user(uid):
    row = q("SELECT role FROM users WHERE id=%s", (uid,), fetch="one")
    if not row:
        abort(404)
    if row["role"] == "admin":
        flash("Cannot delete admin.", "warning")
    else:
        q_commit("DELETE FROM users WHERE id=%s", (uid,))
        flash("User deleted.", "info")
    log_action("admin_delete_user", str(uid))
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/tariff", methods=["GET", "POST"])
@admin_required
def admin_tariff():
    if request.method == "POST":
        try:
            q_commit("""INSERT INTO tariff_settings
                (slab_name,min_units,max_units,rate_per_unit,fixed_charge,is_active)
                VALUES (%s,%s,%s,%s,%s,%s)""",
                (request.form["slab_name"], float(request.form["min_units"]),
                 float(request.form["max_units"]), float(request.form["rate"]),
                 float(request.form.get("fixed", 0)),
                 1 if request.form.get("active") else 0))
            flash("Tariff slab added.", "success")
        except (KeyError, ValueError):
            flash("Invalid tariff values.", "danger")
        return redirect(url_for("admin_tariff"))
    slabs = q("SELECT * FROM tariff_settings ORDER BY min_units", fetch="all")
    return render_template("admin_dashboard.html",
        mode="tariff", slabs=slabs, user_list=[], models=[], logs=[],
        users=0, active=0, bills=0, appliances=0)



@app.route("/admin/train-appliance", methods=["POST"])
@admin_required
def admin_train_appliance():
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "ai_engine", "train_appliance.py")
    if not os.path.isfile(script):
        flash("Appliance training script was not found.", "danger")
        return redirect(url_for("admin_dashboard"))
    try:
        result = subprocess.run(
            [sys.executable, script],
            cwd=os.path.dirname(os.path.abspath(__file__)),
            capture_output=True, text=True, timeout=1800
        )
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "Unknown training error")[-900:]
            flash("Appliance AI training failed: " + detail, "danger")
        else:
            flash("Appliance AI training completed. Check the metrics below.", "success")
            log_action("admin_train_appliance", "Appliance RandomForest/LinearRegression")
    except subprocess.TimeoutExpired:
        flash("Appliance training timed out. Check the terminal and model files.", "danger")
    except Exception as e:
        flash(f"Appliance training failed: {e}", "danger")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/train", methods=["POST"])
@admin_required
def admin_train():
    try:
        import pandas as pd

        households = q(
            "SELECT DISTINCT user_id FROM electricity_bills ORDER BY user_id",
            fetch="all"
        )

        if len(households) != 1:
            flash(
                "Training requires bill history for exactly one household. "
                "Separate household models are needed for multiple households.",
                "warning"
            )
            return redirect(url_for("admin_dashboard"))

        household_id = households[0]["user_id"]

        rows = q("""
            SELECT billing_year AS year,
                   billing_month AS month,
                   units_kwh
            FROM electricity_bills
            WHERE user_id = %s
            ORDER BY billing_year, billing_month
        """, (household_id,), fetch="all")

        if not rows:
            flash("No electricity bill history found in the database.", "danger")
            return redirect(url_for("admin_dashboard"))

        df = pd.DataFrame(rows)
        features = data_processing.build_feature_frame(df)
        results = train_model.train(features, Config.MODEL_FOLDER)

        best = results["best"]
        metrics = results[best]

        q_commit("UPDATE model_versions SET is_active=0")

        q_commit("""
            INSERT INTO model_versions
            (model_name, algorithm, mae, rmse, r2,
             dataset_rows, model_path, is_active)
            VALUES (%s,%s,%s,%s,%s,%s,%s,1)
        """, (
            best,
            best,
            metrics["mae"],
            metrics["rmse"],
            metrics["r2"] if metrics["r2"] is not None else 0,
            metrics["rows"],
            os.path.join(Config.MODEL_FOLDER, f"{best}.joblib")
        ))

        flash(
            f"Household bill model trained using {len(rows)} genuine EB readings. "
            f"Selected: {best}. MAE={metrics['mae']:.2f}, "
            f"RMSE={metrics['rmse']:.2f}.",
            "success"
        )
        log_action("admin_train", best)

    except Exception as e:
        flash(f"Database-based bill training failed: {e}", "danger")

    return redirect(url_for("admin_dashboard"))


# ---------- Combined AI model training ----------
_TRAIN_PROCESS = None
_TRAIN_LOCK = threading.Lock()
_TRAIN_LOG = os.path.join(Config.MODEL_FOLDER, "train_all.log")


@app.route("/admin/train-all", methods=["POST"])
@admin_required
def admin_train_all():
    global _TRAIN_PROCESS

    with _TRAIN_LOCK:
        if _TRAIN_PROCESS is not None and _TRAIN_PROCESS.poll() is None:
            flash("AI model training is already running.", "warning")
            return redirect(url_for("admin_dashboard"))

        script = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "ai_engine", "train_all.py"
        )

        if not os.path.isfile(script):
            flash("Combined training script was not found.", "danger")
            return redirect(url_for("admin_dashboard"))

        try:
            os.makedirs(Config.MODEL_FOLDER, exist_ok=True)

            with open(_TRAIN_LOG, "w", encoding="utf-8") as log_file:
                _TRAIN_PROCESS = subprocess.Popen(
                    [sys.executable, script],
                    cwd=os.path.dirname(os.path.abspath(__file__)),
                    stdout=log_file,
                    stderr=subprocess.STDOUT,
                    start_new_session=True
                )

            log_action("admin_train_all", "Appliance AI and Bill Amount AI")
            flash("Both AI model training jobs have started in the background.", "success")

        except Exception as exc:
            _TRAIN_PROCESS = None
            flash(f"Could not start AI training: {exc}", "danger")

    return redirect(url_for("admin_dashboard"))


@app.route("/admin/train-all/status")
@admin_required
def admin_train_all_status():
    process = _TRAIN_PROCESS
    running = process is not None and process.poll() is None

    output = ""
    if os.path.isfile(_TRAIN_LOG):
        try:
            with open(_TRAIN_LOG, "r", encoding="utf-8", errors="replace") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                f.seek(max(0, size - 5000))
                output = f.read()
        except OSError:
            pass

    if running:
        state = "running"
    elif process is None:
        state = "idle"
    elif process.returncode == 0 and "ALL MODEL TRAINING COMPLETED SUCCESSFULLY" in output:
        state = "completed"
    else:
        state = "failed"

    return jsonify({
        "state": state,
        "running": running,
        "output": output
    })


# ---------- Errors ----------
@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(500)
def handle_error(e):
    code = getattr(e, "code", 500)
    return render_template("index.html", error_code=code), code


# ---------- Jinja helpers ----------
@app.template_filter("month_name")
def month_name(m):
    try:
        return ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][int(m)]
    except Exception:
        return m


# ---------- Bootstrap ----------
with app.app_context():
    try:
        ensure_admin()
    except Exception as e:
        print("ensure_admin failed:", e)

if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5000)