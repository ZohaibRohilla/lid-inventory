from flask import Flask, render_template, request, redirect, session, url_for, Response, flash, abort, jsonify
from models import db, Equipment, ReleaseForm, LabItem, DamageForm, ChemicalForm, User
from rules import check_overdue_items, check_low_stock, OVERDUE_DELTA
from datetime import datetime, timedelta, date
from dateutil.relativedelta import relativedelta
from functools import wraps
from uuid import uuid4
import math
from collections import OrderedDict
from collections import defaultdict, Counter
from sklearn.linear_model import LinearRegression
import numpy as np
from pdf_utils import html_string_to_pdf, equipment_requests_to_pdf, inventory_items_to_pdf
import os
import csv
import io
from sqlalchemy import inspect, text

app = Flask(__name__)

# Database configuration - support both SQLite (local) and PostgreSQL (production)
database_url = os.environ.get('DATABASE_URL')
if database_url:
    # Railway provides DATABASE_URL for PostgreSQL
    # Handle the postgresql:// vs postgresql+psycopg2:// URL scheme
    if database_url.startswith('postgresql://'):
        database_url = database_url.replace('postgresql://', 'postgresql+psycopg2://', 1)
    app.config['SQLALCHEMY_DATABASE_URI'] = database_url
else:
    # Use SQLite for local development
    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///database.db'

app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

# Secret key configuration - use environment variable in production
app.secret_key = os.environ.get('SECRET_KEY', 'your_secret_key')  # Replace with a secure random key

db.init_app(app)

def _ensure_compat_columns():
    existing = {
        column["name"]
        for column in inspect(db.engine).get_columns("user")
    }
    for column_name in ("first_name", "middle_name", "surname"):
        if column_name not in existing:
            db.session.execute(text(f'ALTER TABLE "user" ADD COLUMN {column_name} VARCHAR(100)'))

    release_existing = {
        column["name"]
        for column in inspect(db.engine).get_columns("release_form")
    }
    if "request_ref" not in release_existing:
        db.session.execute(text("ALTER TABLE release_form ADD COLUMN request_ref VARCHAR(40)"))
    db.session.execute(text(
        "UPDATE release_form SET request_ref = ref_code "
        "WHERE (request_ref IS NULL OR request_ref = '') AND ref_code IS NOT NULL"
    ))

    chemical_existing = {
        column["name"]
        for column in inspect(db.engine).get_columns("chemical_form")
    }
    if "request_ref" not in chemical_existing:
        db.session.execute(text("ALTER TABLE chemical_form ADD COLUMN request_ref VARCHAR(40)"))
    db.session.execute(text(
        "UPDATE chemical_form SET request_ref = ref_code "
        "WHERE (request_ref IS NULL OR request_ref = '') AND ref_code IS NOT NULL"
    ))
    db.session.commit()

with app.app_context():
    db.create_all()
    _ensure_compat_columns()

# -------------------------
# Helpers
# -------------------------
def make_ref(prefix: str) -> str:
    """Generate a short unique reference like ERF-20250926-1A2B3C4D."""
    return f"{prefix}-{datetime.utcnow().strftime('%Y%m%d')}-{str(uuid4())[:8].upper()}"

def _normalize_legacy(role):
    if role == 'lid_head':
        return 'admin'
    if role == 'lab_staff':
        return 'staff'
    return role

def _current_user_display_name():
    uid = session.get('user_id')
    if not uid:
        return session.get('display_name') or session.get('username') or ""
    user = User.query.get(uid)
    if user:
        return user.display_name
    return session.get('display_name') or session.get('username') or ""

def _parse_date_soft(s: str):
    """
    Try to parse a date string in common formats. Returns datetime or None.
    Accepts: YYYY-MM-DD, MM/DD/YYYY, YYYY/MM/DD, DD/MM/YYYY
    """
    if not s:
        return None
    s = s.strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%Y/%m/%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(s, fmt)
        except Exception:
            continue
    return None

def _validate_needed_date(date_needed: str):
    if not date_needed:
        return "Date needed is required."
    try:
        date_obj = datetime.strptime(date_needed, '%Y-%m-%d').date()
    except ValueError:
        return "Invalid date format."

    today = datetime.utcnow().date()
    max_date = today + relativedelta(months=4)
    if date_obj < today:
        return "Date must be today or in the future."
    if date_obj > max_date:
        return "Date needed must be within 4 months from today."
    return None

def _validate_activity_no(activity_no: str):
    if not activity_no:
        return None
    if not activity_no.isdigit():
        return "Activity number must be an integer."
    if int(activity_no) > 100:
        return "Activity number must not exceed 100."
    return None

def _combine_time_range(start_time: str, end_time: str):
    start_time = (start_time or "").strip()
    end_time = (end_time or "").strip()
    if not start_time or not end_time:
        return None, "Start time and end time are required."
    if start_time >= end_time:
        return None, "End time must be later than start time."
    return f"{start_time} - {end_time}", None

def _equipment_request_ref(form: ReleaseForm) -> str:
    return form.request_ref or form.ref_code or f"ERF-{form.id}"

def _chemical_request_ref(form: ChemicalForm) -> str:
    return form.request_ref or form.ref_code or f"CRF-{form.id}"

def _equipment_request_groups(forms):
    groups = OrderedDict()
    for form in forms:
        ref = _equipment_request_ref(form)
        if ref not in groups:
            groups[ref] = {
                "request_ref": ref,
                "representative": form,
                "items": [],
                "date_needed": form.date_needed,
                "time_needed": form.schedule,
                "submitted_at": form.submitted_at,
                "instructor": form.instructor,
                "program": form.program,
                "course": form.course,
                "status": form.status,
            }
        group = groups[ref]
        group["items"].append(form)
        if form.submitted_at and (
            not group["submitted_at"] or form.submitted_at < group["submitted_at"]
        ):
            group["submitted_at"] = form.submitted_at
        statuses = {item.status for item in group["items"]}
        if "pending" in statuses:
            group["status"] = "pending"
        elif "declined" in statuses:
            group["status"] = "declined"
        elif statuses == {"approved"}:
            group["status"] = "approved"
    return list(groups.values())

def _chemical_request_groups(forms):
    groups = OrderedDict()
    for form in forms:
        ref = _chemical_request_ref(form)
        if ref not in groups:
            groups[ref] = {
                "request_ref": ref,
                "representative": form,
                "items": [],
                "date_needed": form.date_needed,
                "time_needed": form.schedule,
                "submitted_at": form.submitted_at,
                "instructor": form.instructor,
                "program": form.program,
                "course_code": form.course_code,
                "status": form.status,
            }
        group = groups[ref]
        group["items"].append(form)
        if form.submitted_at and (
            not group["submitted_at"] or form.submitted_at < group["submitted_at"]
        ):
            group["submitted_at"] = form.submitted_at
        statuses = {item.status for item in group["items"]}
        if "pending" in statuses:
            group["status"] = "pending"
        elif "declined" in statuses:
            group["status"] = "declined"
        elif statuses == {"approved"}:
            group["status"] = "approved"
    return list(groups.values())

def _request_descriptor(req, request_type):
    representative = req["representative"]
    if request_type == "chemical":
        return representative.course_code or representative.title or representative.activity_no or "Chemical Request"
    return representative.course or representative.title or representative.activity_no or "Equipment Request"

def _request_receipt_url(req, request_type):
    representative = req["representative"]
    if request_type == "chemical":
        return url_for('receipt_chemical', form_id=representative.id)
    return url_for('receipt_equipment', form_id=representative.id)

def _scheduled_request_groups_for_role(role: str, user_id: int | None, include_past=False, statuses=None):
    statuses = statuses or ['approved']
    equipment_query = ReleaseForm.query.filter(ReleaseForm.status.in_(statuses))
    chemical_query = ChemicalForm.query.filter(ChemicalForm.status.in_(statuses))
    if role == 'faculty':
        equipment_query = equipment_query.filter_by(submitted_by=user_id)
        chemical_query = chemical_query.filter_by(submitted_by=user_id)

    grouped = [
        (req, "equipment")
        for req in _equipment_request_groups(equipment_query.order_by(ReleaseForm.submitted_at.asc()).all())
    ]
    grouped.extend(
        (req, "chemical")
        for req in _chemical_request_groups(chemical_query.order_by(ChemicalForm.submitted_at.asc()).all())
    )
    today = date.today()
    scheduled = []

    for req, request_type in grouped:
        dt = _parse_date_soft(req["date_needed"] or "")
        if not dt:
            continue
        if not include_past and dt.date() < today:
            continue

        target_url = _request_receipt_url(req, request_type)

        item_count = len(req["items"])
        scheduled.append({
            "request_ref": req["request_ref"],
            "request_type": request_type,
            "date_needed": req["date_needed"],
            "time_needed": req["time_needed"] or "",
            "submitted_at": req.get("submitted_at"),
            "item_count": item_count,
            "subject": _request_descriptor(req, request_type),
            "status": req["status"],
            "url": target_url,
            "representative": req["representative"],
            "items": req["items"],
        })

    scheduled.sort(key=lambda r: (r["date_needed"], r["time_needed"], r["request_ref"]))
    return scheduled

def _upcoming_equipment_requests_for_role(role: str, user_id: int | None):
    return _scheduled_request_groups_for_role(role, user_id)

def _filter_forms(forms, q: str, month: int | None, year: int | None, date_attr: str, search_fields: list[str]):
    """
    In-memory filter for forms (we keep models unchanged, so date_needed is a string).
    - q: case-insensitive substring search across given fields
    - month/year: parsed from date_attr using _parse_date_soft
    """
    qnorm = (q or "").strip().lower()
    out = []
    for f in forms:
        # Month/Year filter
        if month or year:
            dt = _parse_date_soft(getattr(f, date_attr, "") or "")
            if not dt:
                # if we can't parse, exclude when filtering by date
                continue
            if year and dt.year != year:
                continue
            if month and dt.month != month:
                continue

        # Search filter
        if qnorm:
            hay = []
            for fld in search_fields:
                val = getattr(f, fld, "")
                if val is None:
                    continue
                hay.append(str(val))
            if qnorm not in " ".join(hay).lower():
                continue

        out.append(f)
    return out

def _filter_equipment_request_groups(forms, q: str, month: int | None, year: int | None):
    groups = _equipment_request_groups(forms)
    qnorm = (q or "").strip().lower()
    out = []
    for group in groups:
        if month or year:
            dt = _parse_date_soft(group.get("date_needed") or "")
            if not dt:
                continue
            if year and dt.year != year:
                continue
            if month and dt.month != month:
                continue

        if qnorm:
            hay = [
                group.get("request_ref") or "",
                group.get("program") or "",
                group.get("course") or "",
                group.get("instructor") or "",
                group.get("date_needed") or "",
                group.get("time_needed") or "",
            ]
            for item in group["items"]:
                hay.extend([
                    str(item.id),
                    item.ref_code or "",
                    item.equipment or "",
                    item.qty or "",
                    item.specs or "",
                ])
            if qnorm not in " ".join(hay).lower():
                continue

        group["item_count"] = len(group["items"])
        group["total_qty"] = sum(_safe_int(item.qty) for item in group["items"])
        out.append(group)

    out.sort(
        key=lambda group: (
            group.get("submitted_at") or datetime.min,
            group["representative"].id
        ),
        reverse=True
    )
    return out

def _safe_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0

def _notification(message, href=None, tone="info", meta=None, key=None):
    return {
        "message": message,
        "href": href,
        "tone": tone,
        "meta": meta,
        "key": key or f"{tone}:{href or ''}:{message}",
    }

def _format_notification_time(value):
    if not value:
        return "Decision date unavailable"
    if hasattr(value, "strftime"):
        return value.strftime("%b %d, %Y at %I:%M %p")
    return str(value)

def _dedupe_notifications(notifications):
    seen = set()
    unique = []
    for notification in notifications:
        if isinstance(notification, dict):
            key = (notification.get("message"), notification.get("href"), notification.get("tone"))
        else:
            key = (str(notification), None, None)
        if key not in seen:
            seen.add(key)
            unique.append(notification)
    return unique

def _faculty_request_decision_notifications(user_id):
    if not user_id:
        return []

    notifications = []
    equipment_forms = ReleaseForm.query.filter(
        ReleaseForm.submitted_by == user_id,
        ReleaseForm.status.in_(["approved", "declined"])
    ).order_by(ReleaseForm.decided_at.desc().nullslast(), ReleaseForm.submitted_at.desc()).all()

    for req in _equipment_request_groups(equipment_forms):
        status = (req.get("status") or "").lower()
        if status not in ("approved", "declined"):
            continue
        ref = req["request_ref"]
        item_count = len(req["items"])
        decided_at = req["representative"].decided_at
        notifications.append(_notification(
            f"Equipment request {ref} was {status}.",
            href=url_for('receipt_equipment', form_id=req["representative"].id),
            tone=status,
            meta=f"{item_count} item{'s' if item_count != 1 else ''} | {_format_notification_time(decided_at)}",
            key=f"equipment:{ref}:{status}:{decided_at.isoformat() if decided_at else ''}"
        ))

    chemical_forms = ChemicalForm.query.filter(
        ChemicalForm.submitted_by == user_id,
        ChemicalForm.status.in_(["approved", "declined"])
    ).order_by(ChemicalForm.decided_at.desc().nullslast(), ChemicalForm.submitted_at.desc()).all()

    for req in _chemical_request_groups(chemical_forms):
        status = (req.get("status") or "").lower()
        if status not in ("approved", "declined"):
            continue
        ref = req["request_ref"]
        item_count = len(req["items"])
        decided_at = req["representative"].decided_at
        notifications.append(_notification(
            f"Chemical request {ref} was {status}.",
            href=url_for('receipt_chemical', form_id=req["representative"].id),
            tone=status,
            meta=f"{item_count} item{'s' if item_count != 1 else ''} | {_format_notification_time(decided_at)}",
            key=f"chemical:{ref}:{status}:{decided_at.isoformat() if decided_at else ''}"
        ))

    return notifications[:10]

def _staff_inventory_notifications():
    notifications = []

    for item in Equipment.query.filter_by(is_returned=False).all():
        overdue = False
        if item.checked_out_at:
            try:
                overdue = datetime.utcnow() - item.checked_out_at > OVERDUE_DELTA
            except Exception:
                overdue = False
        if overdue:
            notifications.append(_notification(
                f"{item.name} is overdue!",
                href=url_for('borrowed_equipment', highlight=item.id),
                tone="pending",
                meta=f"Borrowed by {item.checked_out_by or 'Unknown'}",
                key=f"overdue-equipment:{item.id}"
            ))

    for item in LabItem.query.all():
        if item.stock is not None and item.stock <= 3:
            notifications.append(_notification(
                f"{item.name} is low on stock!",
                href=url_for('view_inventory', highlight=item.id),
                tone="pending",
                meta=f"Current stock: {item.stock}",
                key=f"low-stock:{item.id}:{item.stock}"
            ))

    return notifications

def _get_month_year_args():
    """Utility to parse month/year from query string safely."""
    month = request.args.get('month', '').strip()
    year = request.args.get('year', '').strip()
    month_i = int(month) if month.isdigit() and 1 <= int(month) <= 12 else None
    year_i = int(year) if year.isdigit() and 1900 <= int(year) <= 2100 else None
    return month, year, month_i, year_i

# ---------- Predictive helpers ----------
def _collect_approved_equipment_usage():
    """Return dict: equipment_name -> list of (date, qty) for approved ReleaseForm entries with parseable dates."""
    usage = defaultdict(list)
    approved = ReleaseForm.query.filter(ReleaseForm.status == 'approved').all()
    for f in approved:
        dt = _parse_date_soft(f.date_needed or "")
        if not dt:
            continue
        try:
            qty = int(f.qty)
        except (TypeError, ValueError):
            qty = 0
        if qty <= 0:
            continue
        usage[f.equipment].append((dt, qty))
    return usage

def _daily_series_from_points(points, start_dt, end_dt):
    """Build a daily series dict date->qty between start_dt and end_dt inclusive."""
    day = timedelta(days=1)
    counts = Counter()
    for dt, qty in points:
        dkey = datetime(dt.year, dt.month, dt.day)
        counts[dkey] += qty
    series = {}
    cur = datetime(start_dt.year, start_dt.month, start_dt.day)
    end_key = datetime(end_dt.year, end_dt.month, end_dt.day)
    while cur <= end_key:
        series[cur] = counts.get(cur, 0)
        cur += day
    return series

def _forecast_simple(daily_series, horizon_days=30, lead_time_days=7):
    """Naive forecast: avg daily usage over the window * horizon. Reorder point ~= avg*lead_time * 1.2 safety."""
    if not daily_series:
        return 0, 0
    values = list(daily_series.values())
    avg = sum(values) / len(values) if values else 0.0
    forecast = int(round(avg * max(horizon_days, 1)))
    reorder_point = int(math.ceil(avg * max(lead_time_days, 1) * 1.2))
    return max(forecast, 0), max(reorder_point, 0)

def _status_from(stock, reorder_point, forecast):
    if stock <= 0:
        return "Stockout", "danger"
    if stock <= reorder_point:
        return "Reorder", "warning"
    if stock < forecast:
        return "At Risk", "warning"
    return "OK", "success"

def _last_n_month_keys(n=6, today=None):
    if today is None:
        today = datetime.utcnow()
    # Build last n month keys like 'YYYY-MM' (older -> newer)
    keys = []
    year = today.year
    month = today.month
    for _ in range(n):
        keys.append(f"{year:04d}-{month:02d}")
        month -= 1
        if month == 0:
            month = 12
            year -= 1
    keys.reverse()
    return keys

def ml_forecast_from_series(daily_series, horizon_days=30):
    """
    ML forecast using scikit-learn linear regression.

    Treats each day in the historical series as a time step (x = 0,1,2,...)
    and fits a straight line qty = a*x + b, then projects forward horizon_days.
    Returns the total predicted demand over the next horizon_days.
    """
    if not daily_series:
        return 0

    values = list(daily_series.values())
    n = len(values)
    if n == 0:
        return 0

    # x = [0, 1, ..., n-1], y = daily qty
    X = np.arange(n).reshape(-1, 1)
    y = np.array(values, dtype=float)

    # If all values are the same, just use that as constant demand
    if np.all(y == y[0]):
        return int(max(y[0] * horizon_days, 0))

    model = LinearRegression()
    model.fit(X, y)

    # Predict for the next horizon_days
    future_X = np.arange(n, n + horizon_days).reshape(-1, 1)
    future_pred = model.predict(future_X)

    # Clip negatives to zero
    future_pred = np.clip(future_pred, 0, None)

    return int(round(float(future_pred.sum())))


def reorder_point_from_series(daily_series, lead_time_days=7, safety_factor=1.2):
    """
    Compute a simple reorder point from the historical average daily demand.
    """
    if not daily_series:
        return 0

    values = list(daily_series.values())
    avg = sum(values) / len(values) if values else 0.0
    return int(math.ceil(avg * max(lead_time_days, 1) * safety_factor))

# -------------------------
# Auth & Role Guards
# -------------------------
def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

def role_required(roles):
    """
    Ensure the logged-in user has one of the allowed roles.
    """
    def wrapper(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            if 'user_id' not in session:
                return redirect(url_for('login'))
            user_role = _normalize_legacy(session.get('role'))
            if user_role not in roles:
                flash("You do not have permission to access that page.", "danger")
                return redirect(url_for('main_menu'))
            return f(*args, **kwargs)
        return decorated
    return wrapper

def _require_admin():
    role = _normalize_legacy(session.get('role'))
    if role != 'admin':
        abort(403)

def add_labitem_maintenance_columns():
    """One-time helper to add maintenance columns to LabItem without dropping data."""
    from sqlalchemy import text
    conn = db.engine.connect()
    try:
        conn.execute(text(
            "ALTER TABLE lab_item ADD COLUMN maintenance_status VARCHAR(100);"
        ))
    except Exception as e:
        print("maintenance_status column may already exist:", e)
    try:
        conn.execute(text(
            "ALTER TABLE lab_item ADD COLUMN maintenance_notes VARCHAR(255);"
        ))
    except Exception as e:
        print("maintenance_notes column may already exist:", e)
    conn.close()

# -------------------------
# Routes
# -------------------------

# Force all users to land on login
@app.route('/')
def home():
    return redirect(url_for('login'))

@app.route('/main')
@login_required
def main_menu():
    role = _normalize_legacy(session.get('role'))

    # Role-based notifications
    notifications = []

    if role in ('staff', 'admin'):
        notifications.extend(_staff_inventory_notifications())

    elif role == 'faculty':
        notifications.extend(_faculty_request_decision_notifications(session.get('user_id')))

    # Ensure notifications are unique (avoid accidental duplicates)
    notifications = _dedupe_notifications(notifications)

    # All LabItem Inventory with low stock flag
    lab_inventory = []
    try:
        items = LabItem.query.all()
        for item in items:
            lab_inventory.append({
                "name": item.name,
                "stock": item.stock,
                "low_stock": item.stock <= 3
            })
    except Exception as e:
        print(f"Error fetching lab inventory: {e}")
        lab_inventory = []

    # Monthly Trends (last 6 months)
    trends_data = {"labels": [], "values": []}
    try:
        month_keys = _last_n_month_keys(6)
        eq_per_month = {k: 0 for k in month_keys}
        for f in ReleaseForm.query.filter_by(status='approved').all():
            dt = _parse_date_soft(f.date_needed or "")
            if not dt:
                continue
            key = f"{dt.year:04d}-{dt.month:02d}"
            if key in eq_per_month:
                try:
                    eq_per_month[key] += int(f.qty)
                except Exception:
                    eq_per_month[key] += 0

        trends_data = {
            "labels": month_keys,
            "values": [eq_per_month[k] for k in month_keys]
        }
    except Exception as e:
        print(f"Error fetching trends data: {e}")
        trends_data = {"labels": [], "values": []}

    scheduled_requests = []
    try:
        scheduled_requests = _upcoming_equipment_requests_for_role(role, session.get('user_id'))
    except Exception as e:
        print(f"Error fetching scheduled requests: {e}")
        scheduled_requests = []

    return render_template(
        'main_menu.html',
        role=role,
        notifications=notifications,
        lab_inventory=lab_inventory,
        trends_data=trends_data,
        scheduled_requests=scheduled_requests
    )

# -------------------------
# Auth: Login / Logout / Register
# -------------------------
@app.route('/login', methods=['GET', 'POST'])
def login():
    # If already logged in, go to main menu
    if session.get('user_id'):
        return redirect(url_for('main_menu'))

    if request.method == 'POST':
        username = request.form['username'].strip().lower()
        password = request.form['password']
        user = User.query.filter_by(username=username).first()

        if user and user.check_password(password):
            # Enforce approval status; default to 'approved' if field is absent
            status = (getattr(user, 'status', 'approved') or 'approved').lower()
            if status == 'pending':
                return render_template('login.html', error='Your account is pending admin approval.')
            if status == 'declined':
                note = getattr(user, 'decision_notes', '') or 'Please contact the administrator.'
                return render_template('login.html', error=f'Your account was declined. {note}')

            session['user_id'] = user.id
            session['role'] = _normalize_legacy(getattr(user, 'role', None))
            session['username'] = user.username
            session['display_name'] = user.display_name
            
            return redirect(url_for('main_menu'))

        return render_template('login.html', error='Invalid username or password')
    return render_template('login.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    # Public: Faculty self-registers; role auto = 'faculty'
    if session.get('user_id'):
        return redirect(url_for('main_menu'))

    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        username = request.form.get('username', '').strip()
        first_name = request.form.get('first_name', '').strip()
        middle_name = request.form.get('middle_name', '').strip()
        surname = request.form.get('surname', '').strip()
        faculty_number = request.form.get('faculty_number', '').strip()
        password = request.form.get('password', '')

        # Basic validation
        if not email or not username or not first_name or not surname or not password:
            flash("Email, Username, First Name, Surname, and Password are required.", "danger")
            return render_template('register.html')

        # Validate username format (no spaces, no uppercase letters)
        if ' ' in username or username != username.lower():
            flash("Username must be lowercase with no spaces", "danger")
            return render_template('register.html')

        # Lowercase the username before database checks
        username = username.lower()

        if User.query.filter_by(username=username).first():
            flash("Username already taken.", "danger")
            return render_template('register.html')

        if User.query.filter_by(email=email).first():
            flash("Email already registered.", "danger")
            return render_template('register.html')

        # Create user as FACULTY by default and mark as PENDING
        user = User(
            username=username,
            email=email,
            faculty_number=faculty_number,
            first_name=first_name,
            middle_name=middle_name,
            surname=surname,
            role='faculty'
        )
        user.set_password(password)
        # approval fields (must exist in your User model)
        setattr(user, 'status', 'pending')
        setattr(user, 'created_at', datetime.utcnow())
        db.session.add(user)
        db.session.commit()

        flash("Registration received. An admin will review your account shortly.", "success")
        return redirect(url_for('login'))

    return render_template('register.html')

@app.route('/logout')
def logout():
    session.pop('user_id', None)
    session.pop('role', None)
    session.pop('username', None)
    session.pop('display_name', None)
    return redirect(url_for('login'))

# -------------------------
# Admin: Pending account approvals
# -------------------------
@app.route('/pending-accounts')
@login_required
def pending_accounts():
    _require_admin()
    q = (request.args.get('q') or '').strip().lower()
    users = User.query.filter(getattr(User, 'status') == 'pending').order_by(User.id.asc()).all()
    if q:
        users = [
            user for user in users
            if q in (user.username or "").lower()
            or q in (user.email or "").lower()
            or q in (user.faculty_number or "").lower()
            or q in (user.first_name or "").lower()
            or q in (user.middle_name or "").lower()
            or q in (user.surname or "").lower()
            or q in (user.display_name or "").lower()
        ]
    return render_template('pending_accounts.html', users=users, q=q)

@app.route('/pending-accounts/<int:user_id>/approve', methods=['POST'])
@login_required
def approve_account(user_id):
    _require_admin()
    user = User.query.get_or_404(user_id)
    if getattr(user, 'status', 'approved') != 'pending':
        flash("User is not pending.", "warning")
        return redirect(url_for('pending_accounts'))
    setattr(user, 'status', 'approved')
    setattr(user, 'decided_by', session.get('user_id'))
    setattr(user, 'decided_at', datetime.utcnow())
    db.session.commit()
    flash(f"Approved account for '{user.username}'.", "success")
    return redirect(url_for('pending_accounts'))

@app.route('/pending-accounts/<int:user_id>/decline', methods=['POST'])
@login_required
def decline_account(user_id):
    _require_admin()
    user = User.query.get_or_404(user_id)
    if getattr(user, 'status', 'approved') != 'pending':
        flash("User is not pending.", "warning")
        return redirect(url_for('pending_accounts'))
    notes = (request.form.get('decision_notes') or '').strip()
    setattr(user, 'status', 'declined')
    setattr(user, 'decided_by', session.get('user_id'))
    setattr(user, 'decided_at', datetime.utcnow())
    setattr(user, 'decision_notes', notes)
    db.session.commit()
    flash(f"Declined account for '{user.username}'.", "warning")
    return redirect(url_for('pending_accounts'))

# -------------------------
# Quick checkout (Equipment)  -> staff/admin
# -------------------------
@app.route('/add', methods=['GET', 'POST'])
@login_required
@role_required(['staff', 'admin'])
def add_item():
    if request.method == 'POST':
        name = request.form['name'].strip()
        checked_out_by = request.form['user'].strip()

        if not name or not checked_out_by:
            flash("Item name and user are required!", "danger")
            return redirect('/add')

        new_item = Equipment(
            name=name,
            checked_out_by=checked_out_by,
            checked_out_at=datetime.utcnow(),
            is_returned=False
        )
        db.session.add(new_item)
        db.session.commit()
        return redirect('/main')
    return render_template('add_item.html')

# -------------------------
# Return & Delete          -> staff/admin
# -------------------------
@app.route('/return/<int:item_id>')
@login_required
@role_required(['staff', 'admin'])
def return_item(item_id):
    item = Equipment.query.get_or_404(item_id)
    if not item.is_returned:
        item.is_returned = True
        item.returned_at = datetime.utcnow()

        # Restore stock in LabItem (one unit per Equipment row)
        lab_item = LabItem.query.filter_by(name=item.name).first()
        if lab_item:
            lab_item.stock += 1

        db.session.commit()

    return redirect(url_for('borrowed_equipment'))

@app.route('/delete/<int:item_id>')
@login_required
@role_required(['staff', 'admin'])
def delete_item(item_id):
    item = Equipment.query.get_or_404(item_id)
    db.session.delete(item)
    db.session.commit()
    return redirect('/main')

# -------------------------
# Release Form (faculty) -> submit as "pending"; stock handled on approval
# -------------------------
def _release_form_context():
    inventory_stock = {}
    programs = []
    subjects = []
    grade_levels = []

    try:
        items = LabItem.query.all()
        for item in items:
            inventory_stock[item.name] = item.stock

        program_records = db.session.query(ReleaseForm.program).filter(
            ReleaseForm.program != None,
            ReleaseForm.program != ''
        ).distinct().all()
        programs = sorted(list(set([p[0] for p in program_records if p[0]])))

        course_records = db.session.query(ReleaseForm.course).filter(
            ReleaseForm.course != None,
            ReleaseForm.course != ''
        ).distinct().all()
        subjects = sorted(list(set([c[0] for c in course_records if c[0]])))

        section_records = db.session.query(ReleaseForm.section).filter(
            ReleaseForm.section != None,
            ReleaseForm.section != ''
        ).distinct().all()
        grade_levels = sorted(list(set([s[0] for s in section_records if s[0]])))
    except Exception as e:
        print(f"Error fetching release form context: {e}")

    return {
        "inventory_stock": inventory_stock,
        "programs": programs,
        "subjects": subjects,
        "grade_levels": grade_levels,
        "instructor_name": _current_user_display_name(),
    }

@app.route('/release_form', methods=['GET', 'POST'])
@login_required
def release_form():
    if request.method == 'POST':
        try:
            # Get basic details
            program = request.form.get('program', '').strip()
            course = request.form.get('course', '').strip()
            title = request.form.get('title', '').strip()
            section = request.form.get('section', '').strip()
            description = request.form.get('description', '').strip()
            activity_no = request.form.get('activity_no', '').strip()
            schedule, schedule_error = _combine_time_range(
                request.form.get('time_start', ''),
                request.form.get('time_end', '')
            )
            group_count = request.form.get('group_count', '').strip()
            date_needed = request.form.get('date_needed', '').strip()
            instructor = _current_user_display_name()
            instructor_signature = request.form.get('instructor_signature', '').strip()
            
            # Validate required dropdown fields are not empty
            if not program:
                flash("Program is required.", "danger")
                return render_template('release_form.html', **_release_form_context())
            if not course:
                flash("Subject/Course is required.", "danger")
                return render_template('release_form.html', **_release_form_context())
            if not instructor:
                flash("Could not determine the logged-in instructor name.", "danger")
                return render_template('release_form.html', **_release_form_context())

            for validation_error in (
                _validate_activity_no(activity_no),
                schedule_error,
                _validate_needed_date(date_needed),
            ):
                if validation_error:
                    flash(validation_error, "danger")
                    return render_template('release_form.html', **_release_form_context())
            
            # Process multiple equipment items
            i = 1
            created_count = 0
            insufficient_stock_errors = []
            
            # First pass: validate all quantities against available stock
            while f'equipment_{i}' in request.form:
                equipment = request.form.get(f'equipment_{i}', '').strip()
                qty = request.form.get(f'qty_{i}', '1')
                
                if equipment and qty:
                    try:
                        qty_int = int(qty)
                    except ValueError:
                        qty_int = 1
                    
                    # Check if LabItem exists and has sufficient stock
                    lab_item = LabItem.query.filter_by(name=equipment).first()
                    if not lab_item:
                        insufficient_stock_errors.append(f"Equipment '{equipment}' not found in inventory.")
                    elif qty_int > lab_item.stock:
                        insufficient_stock_errors.append(
                            f"Equipment '{equipment}': requested {qty_int}, but only {lab_item.stock} available."
                        )
                
                i += 1
            
            # If any stock errors, flash them and return without saving
            if insufficient_stock_errors:
                for error in insufficient_stock_errors:
                    flash(error, "danger")
                return render_template('release_form.html', **_release_form_context())
            
            # Second pass: create forms if all validations passed
            i = 1
            created_count = 0
            request_ref = make_ref('ERF')
            while f'equipment_{i}' in request.form:
                equipment = request.form.get(f'equipment_{i}', '').strip()
                qty = request.form.get(f'qty_{i}', '1')
                specs = request.form.get(f'specs_{i}', '')
                
                if equipment and qty:
                    try:
                        qty_int = int(qty)
                    except ValueError:
                        qty_int = 1
                    
                    # Create ReleaseForm entry for each equipment
                    form = ReleaseForm(
                        program=program,
                        course=course,
                        title=title,
                        section=section,
                        description=description,
                        activity_no=activity_no,
                        schedule=schedule,
                        group_count=group_count,
                        date_needed=date_needed,
                        instructor=instructor,
                        instructor_signature=instructor_signature,
                        equipment=equipment,
                        qty=qty_int,
                        specs=specs,
                        status='pending',
                        submitted_by=session.get('user_id'),
                        submitted_at=datetime.utcnow(),
                        request_ref=request_ref,
                        ref_code=make_ref('ERF')
                    )
                    db.session.add(form)
                    created_count += 1
                
                i += 1
            
            if created_count > 0:
                db.session.commit()
                flash(f'Equipment request {request_ref} submitted successfully! ({created_count} item{"s" if created_count > 1 else ""} added)', 'success')
                return redirect(url_for('my_requests'))
            else:
                flash('No equipment items were added. Please add at least one item.', 'warning')
                return redirect(url_for('release_form'))
        
        except Exception as e:
            db.session.rollback()
            print(f"Error submitting release form: {e}")
            flash('Error submitting form. Please try again.', 'error')
            return redirect(url_for('release_form'))
    
    return render_template('release_form.html', **_release_form_context())

# -------------------------
# Inventory (LabItem) -> staff/admin
# -------------------------
@app.route('/inventory')
@login_required
@role_required(['staff', 'admin'])
def view_inventory():
    items = LabItem.query.order_by(LabItem.name.asc()).all()
    notifications = _get_notifications()
    highlight_id = request.args.get('highlight', '').strip()
    low_stock_count = sum(1 for item in items if 0 < _safe_int(item.stock) <= 3)
    out_of_stock_count = sum(1 for item in items if _safe_int(item.stock) <= 0)
    return render_template(
        'inventory.html',
        items=items,
        notifications=notifications,
        highlight_id=highlight_id,
        summary={
            "total_items": len(items),
            "total_stock": sum(_safe_int(item.stock) for item in items),
            "available": len(items) - low_stock_count - out_of_stock_count,
            "low_stock": low_stock_count,
            "out_of_stock": out_of_stock_count,
        }
    )

@app.route("/inventory/add", methods=["GET", "POST"])
@login_required
@role_required(["staff", "admin"])
def add_lab_item():
    if request.method == "POST":
        name = request.form["name"].strip()
        stock = request.form["stock"]
        description = request.form["description"]
        maintenance_status = request.form.get("maintenance_status", "").strip()
        maintenance_notes = request.form.get("maintenance_notes", "").strip()

        if not name or not stock.isdigit() or int(stock) < 0:
            flash("Valid name and stock count are required.", "danger")
            return redirect("/inventory/add")

        item = LabItem(
            name=name,
            stock=int(stock),
            description=description,
            maintenance_status=maintenance_status,
            maintenance_notes=maintenance_notes,
        )
        db.session.add(item)
        db.session.commit()
        flash("Inventory item added successfully.", "success")
        return redirect("/inventory")

    return render_template("inventory_form.html", mode="Add", item=None)

@app.route("/inventory/edit/<int:item_id>", methods=["GET", "POST"])
@login_required
@role_required(["staff", "admin"])
def edit_lab_item(item_id):
    item = LabItem.query.get_or_404(item_id)

    if request.method == "POST":
        name = request.form["name"].strip()
        stock = request.form["stock"]
        description = request.form["description"]
        maintenance_status = request.form.get("maintenance_status", "").strip()
        maintenance_notes = request.form.get("maintenance_notes", "").strip()

        if not name or not stock.isdigit() or int(stock) < 0:
            flash("Valid name and stock count are required.", "danger")
            return redirect(f"/inventory/edit/{item.id}")

        item.name = name
        item.stock = int(stock)
        item.description = description
        item.maintenance_status = maintenance_status
        item.maintenance_notes = maintenance_notes

        db.session.commit()
        flash("Inventory item updated successfully.", "success")
        return redirect("/inventory")

    return render_template("inventory_form.html", mode="Edit", item=item)

@app.route('/inventory/print-pdf')
@login_required
@role_required(['staff', 'admin'])
def print_inventory_pdf():
    items = LabItem.query.order_by(LabItem.name.asc()).all()
    pdf = inventory_items_to_pdf(items, generated_at=datetime.now(), low_threshold=3)
    response = Response(pdf, mimetype='application/pdf')
    response.headers['Content-Disposition'] = f'inline; filename=inventory_report_{datetime.now().strftime("%Y%m%d_%H%M%S")}.pdf'
    return response
    
    # Generate HTML for PDF
    html_content = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
        <title>Equipment Inventory Report</title>
    </head>
    <body>
        <div class="header">
            <h1>Equipment Inventory Report</h1>
            <p>University of Santo Tomas – Legazpi</p>
            <p>Laboratory and Instrumentation Department</p>
            <p>Generated on: {datetime.now().strftime('%B %d, %Y at %I:%M %p')}</p>
        </div>
        
        <table>
            <thead>
                <tr>
                    <th>Name</th>
                    <th>Stock</th>
                    <th>Description</th>
                    <th>Status</th>
                </tr>
            </thead>
            <tbody>
    """
    
    if items:
        for item in items:
            stock = int(item.stock)
            if stock <= 0:
                status = 'Out of Stock'
            elif stock < 3:
                status = 'Low'
            else:
                status = 'OK'
            
            description = item.description if item.description else '—'
            
            html_content += f"""
                <tr>
                    <td>{item.name}</td>
                    <td>{item.stock}</td>
                    <td>{description}</td>
                    <td>{status}</td>
                </tr>
            """
    else:
        html_content += """
                <tr>
                    <td colspan="4">No inventory items yet.</td>
                </tr>
        """
    
    html_content += """
            </tbody>
        </table>
        
        <div class="footer">
            <p>This is an official document from the Laboratory and Instrumentation Department</p>
        </div>
    </body>
    </html>
    """
    
    # Generate PDF
    pdf = html_string_to_pdf(html_content)
    
    # Return as download
    response = Response(pdf, mimetype='application/pdf')
    response.headers['Content-Disposition'] = f'inline; filename=inventory_report_{datetime.now().strftime("%Y%m%d_%H%M%S")}.pdf'
    return response

# -------------------------
# Chemical Release Form (faculty) -> submit as "pending"
# -------------------------
@app.route('/chemical-release-form', methods=['GET', 'POST'])
@login_required
@role_required(['faculty'])
def chemical_release_form():
    if request.method == 'POST':
        program = request.form.get('program', '').strip()
        course_code = request.form.get('course_code', '').strip()
        activity_no = request.form.get('activity_no', '').strip()
        date_needed = request.form.get('date_needed', '').strip()
        instructor = _current_user_display_name()
        schedule, schedule_error = _combine_time_range(
            request.form.get('time_start', ''),
            request.form.get('time_end', '')
        )

        if not program or not course_code:
            flash("Program and Course Code are required.", "danger")
            return redirect('/chemical-release-form')
        if not instructor:
            flash("Could not determine the logged-in instructor name.", "danger")
            return redirect('/chemical-release-form')

        for validation_error in (
            _validate_activity_no(activity_no),
            schedule_error,
            _validate_needed_date(date_needed),
        ):
            if validation_error:
                flash(validation_error, "danger")
                return redirect('/chemical-release-form')

        created_count = 0
        i = 1
        request_ref = make_ref('CRF')
        while f'chemical_name_{i}' in request.form:
            chemical_name = request.form.get(f'chemical_name_{i}', '').strip()
            volume_needed = request.form.get(f'volume_needed_{i}', '').strip()
            if chemical_name and volume_needed:
                if not volume_needed.isdigit() or int(volume_needed) <= 0:
                    flash(f"Volume/weight for {chemical_name} must be a positive integer.", "danger")
                    return redirect('/chemical-release-form')

                form = ChemicalForm(
                    program=program,
                    course_code=course_code,
                    title=request.form.get('title', '').strip(),
                    section=request.form.get('section', '').strip(),
                    course_description=request.form.get('course_description', '').strip(),
                    activity_no=activity_no,
                    schedule=schedule,
                    group_count=request.form.get('group_count', '').strip(),
                    date_needed=date_needed,
                    instructor=instructor,
                    instructor_signature=request.form.get('instructor_signature', '').strip(),
                    chemical_name=chemical_name,
                    formula=request.form.get(f'formula_{i}', '').strip(),
                    concentration=request.form.get(f'concentration_{i}', '').strip(),
                    is_concentrated=request.form.get(f'is_concentrated_{i}', '').strip(),
                    volume_needed=volume_needed,
                    instructions='',
                    remarks='',
                    received_by='',
                    received_date='',
                    returned_to='',
                    returned_date='',
                    released_to='',
                    released_date='',
                    status='pending',
                    submitted_at=datetime.utcnow(),
                    request_ref=request_ref,
                    ref_code=request_ref if created_count == 0 else make_ref('CRF'),
                    submitted_by=session.get('user_id')
                )
                db.session.add(form)
                created_count += 1
            i += 1

        if created_count == 0:
            flash("Please add at least one chemical.", "warning")
            return redirect('/chemical-release-form')

        db.session.commit()
        flash(f"Chemical request submitted for staff approval. Reference: {request_ref}", "success")
        return redirect('/main')
    return render_template('chemical_form.html', instructor_name=_current_user_display_name())

# -------------------------
# Damage Form -> staff only
# -------------------------
@app.route('/damage-form', methods=['GET', 'POST'])
@login_required
@role_required(['staff'])  # staff only
def damage_form():
    if request.method == 'POST':
        if not request.form['name'] or not request.form['material_name']:
            flash("Name and Material Name are required.", "danger")
            return redirect('/damage-form')

        if not request.form['qty'].isdigit() or int(request.form['qty']) <= 0:
            flash("Quantity must be a positive number.", "danger")
            return redirect('/damage-form')

        form = DamageForm(
            name=request.form['name'],
            contact_no=request.form['contact_no'],
            subject_course=request.form['subject_course'],
            semester=request.form['semester'],
            date=request.form['date'],
            student_no=request.form['student_no'],
            year_program=request.form['year_program'],
            school_year=request.form['school_year'],
            qty=request.form['qty'],
            material_name=request.form['material_name'],
            specification=request.form['specification'],
            verified_by=request.form['verified_by'],
            price=request.form['price'],
            action_taken=request.form['action_taken']
        )
        db.session.add(form)
        db.session.commit()
        return redirect('/main')
    return render_template('damage_form.html')

# -------------------------
# STAFF Approvals Dashboard (existing)
# -------------------------
@app.route('/approvals')
@login_required
@role_required(['staff'])  # Approvals are for staff
def approvals_dashboard():
    pending_equipment_forms = ReleaseForm.query.filter_by(status='pending').order_by(ReleaseForm.submitted_at.asc()).all()
    pending_equipment = _equipment_request_groups(pending_equipment_forms)
    pending_chemical_forms = ChemicalForm.query.filter_by(status='pending').order_by(ChemicalForm.submitted_at.asc()).all()
    pending_chemical = _chemical_request_groups(pending_chemical_forms)
    return render_template('approvals.html',
                           pending_equipment=pending_equipment,
                           pending_chemical=pending_chemical)

# ---- Approve/Decline Equipment ----
@app.route('/approvals/equipment/<int:form_id>/approve', methods=['POST'])
@login_required
@role_required(['staff'])
def approve_equipment(form_id):
    form = ReleaseForm.query.get_or_404(form_id)
    if form.status != 'pending':
        flash("This request is not pending.", "warning")
        return redirect(url_for('approvals_dashboard'))

    request_ref = form.request_ref
    forms = ReleaseForm.query.filter_by(request_ref=request_ref, status='pending').all() if request_ref else [form]
    if not forms:
        forms = [form]

    lab_items = {}
    for item in forms:
        try:
            qty = int(item.qty)
        except (TypeError, ValueError):
            qty = 0
        if qty <= 0:
            flash(f"Invalid quantity on {item.equipment}.", "danger")
            return redirect(url_for('approvals_dashboard'))

        lab_item = LabItem.query.filter_by(name=item.equipment).first()
        if not lab_item or lab_item.stock < qty:
            available = lab_item.stock if lab_item else 0
            flash(f"Not enough stock for {item.equipment}. Available: {available}, requested: {qty}.", "danger")
            return redirect(url_for('approvals_dashboard'))
        lab_items[item.id] = (lab_item, qty)

    checkout_time = datetime.utcnow()
    decided_at = datetime.utcnow()
    for item in forms:
        lab_item, qty = lab_items[item.id]
        lab_item.stock -= qty
        for _ in range(qty):
            equipment_checkout = Equipment(
                name=item.equipment,
                checked_out_by=item.instructor or "Unknown",
                checked_out_at=checkout_time,
                is_returned=False
            )
            db.session.add(equipment_checkout)

        item.status = 'approved'
        item.decided_by = session.get('user_id')
        item.decided_at = decided_at
    db.session.commit()

    flash(f"Approved equipment request {_equipment_request_ref(form)}.", "success")
    return redirect(url_for('approvals_dashboard'))

@app.route('/approvals/equipment/<int:form_id>/decline', methods=['POST'])
@login_required
@role_required(['staff'])
def decline_equipment(form_id):
    form = ReleaseForm.query.get_or_404(form_id)
    if form.status != 'pending':
        flash("This request is not pending.", "warning")
        return redirect(url_for('approvals_dashboard'))

    request_ref = form.request_ref
    forms = ReleaseForm.query.filter_by(request_ref=request_ref, status='pending').all() if request_ref else [form]
    if not forms:
        forms = [form]

    reason = (request.form.get('reason') or '').strip()
    decided_at = datetime.utcnow()
    for item in forms:
        item.status = 'declined'
        item.decision_notes = reason
        item.decided_by = session.get('user_id')
        item.decided_at = decided_at
    db.session.commit()
    flash(f"Declined equipment request {_equipment_request_ref(form)}." + (f" Reason: {reason}" if reason else ""), "warning")
    return redirect(url_for('approvals_dashboard'))

# ---- Approve/Decline Chemical ----
@app.route('/approvals/chemical/<int:form_id>/approve', methods=['POST'])
@login_required
@role_required(['staff'])
def approve_chemical(form_id):
    form = ChemicalForm.query.get_or_404(form_id)
    if form.status != 'pending':
        flash("This request is not pending.", "warning")
        return redirect(url_for('approvals_dashboard'))

    request_ref = form.request_ref
    forms = ChemicalForm.query.filter_by(request_ref=request_ref, status='pending').all() if request_ref else [form]
    if not forms:
        forms = [form]

    decided_at = datetime.utcnow()
    for item in forms:
        item.status = 'approved'
        item.decided_by = session.get('user_id')
        item.decided_at = decided_at
    db.session.commit()
    flash(f"Approved chemical request {_chemical_request_ref(form)}.", "success")
    return redirect(url_for('approvals_dashboard'))

@app.route('/approvals/chemical/<int:form_id>/decline', methods=['POST'])
@login_required
@role_required(['staff'])
def decline_chemical(form_id):
    form = ChemicalForm.query.get_or_404(form_id)
    if form.status != 'pending':
        flash("This request is not pending.", "warning")
        return redirect(url_for('approvals_dashboard'))

    request_ref = form.request_ref
    forms = ChemicalForm.query.filter_by(request_ref=request_ref, status='pending').all() if request_ref else [form]
    if not forms:
        forms = [form]

    reason = (request.form.get('reason') or '').strip()
    decided_at = datetime.utcnow()
    for item in forms:
        item.status = 'declined'
        item.decision_notes = reason
        item.decided_by = session.get('user_id')
        item.decided_at = decided_at
    db.session.commit()
    flash(f"Declined chemical request {_chemical_request_ref(form)}." + (f" Reason: {reason}" if reason else ""), "warning")
    return redirect(url_for('approvals_dashboard'))

# -------------------------
# Faculty: My Requests + Receipts
# -------------------------
@app.route('/my-requests')
@login_required
@role_required(['faculty'])
def my_requests():
    uid = session.get('user_id')
    
    # Get all requests (pending, approved, declined) for this faculty member
    # Ordered by most recent first
    equipment_forms = ReleaseForm.query.filter_by(submitted_by=uid).order_by(ReleaseForm.submitted_at.desc()).all()
    equipment_reqs = _equipment_request_groups(equipment_forms)
    chemical_forms = ChemicalForm.query.filter_by(submitted_by=uid).order_by(ChemicalForm.submitted_at.desc()).all()
    chemical_reqs = _chemical_request_groups(chemical_forms)
    
    print(f"Faculty {uid}: Found {len(equipment_reqs)} equipment requests and {len(chemical_reqs)} chemical requests")
    
    return render_template('my_requests.html',
                           equipment_reqs=equipment_reqs,
                           chemical_reqs=chemical_reqs)

def _can_view_receipt(form_owner_id: int) -> bool:
    """Faculty can view their own; staff/admin can view all."""
    role = _normalize_legacy(session.get('role'))
    if role in ('staff', 'admin'):
        return True
    return form_owner_id == session.get('user_id')

@app.route('/receipt/equipment/<int:form_id>')
@login_required
def receipt_equipment(form_id):
    form = ReleaseForm.query.get_or_404(form_id)
    owner_id = form.submitted_by or 0
    if not _can_view_receipt(owner_id):
        abort(403)
    if form.request_ref:
        items = ReleaseForm.query.filter_by(request_ref=form.request_ref).order_by(ReleaseForm.id.asc()).all()
    else:
        items = [form]
    return render_template(
        'receipt_equipment.html',
        form=form,
        items=items,
        request_ref=_equipment_request_ref(form),
        can_print=(form.status == 'approved')
    )

@app.route('/receipt/chemical/<int:form_id>')
@login_required
def receipt_chemical(form_id):
    form = ChemicalForm.query.get_or_404(form_id)
    owner_id = form.submitted_by or 0
    if not _can_view_receipt(owner_id):
        abort(403)
    if form.request_ref:
        items = ChemicalForm.query.filter_by(request_ref=form.request_ref).order_by(ChemicalForm.id.asc()).all()
    else:
        items = [form]
    return render_template(
        'receipt_chemical.html',
        form=form,
        items=items,
        request_ref=_chemical_request_ref(form)
    )

@app.route('/usage-history')
@login_required
@role_required(['staff', 'admin'])
def usage_history():
    # Use approved ReleaseForm records as usage source
    forms = ReleaseForm.query.filter_by(status='approved').order_by(
        ReleaseForm.date_needed.asc()
    ).all()

    return render_template('usage_history.html', forms=forms)

# -------------------------
# View Submitted Forms -> admin
# (now with search + month/year filters; only APPROVED records)
# -------------------------
@app.route('/view-submitted-forms')
@login_required
@role_required(['admin'])
def view_submitted_forms():
    equipment_forms = ReleaseForm.query.all()
    chemical_forms = ChemicalForm.query.all()
    damage_forms = DamageForm.query.all()

    def _status_summary(forms):
        counts = Counter((form.status or 'pending').lower() for form in forms)
        latest = max(
            forms,
            key=lambda form: (form.submitted_at or datetime.min, form.id),
            default=None
        )
        latest_label = "No submissions yet"
        if latest and latest.submitted_at:
            latest_label = latest.submitted_at.strftime("%b %d, %Y")
        elif latest:
            latest_label = f"Record #{latest.id}"
        return {
            "total": len(forms),
            "pending": counts.get("pending", 0),
            "approved": counts.get("approved", 0),
            "declined": counts.get("declined", 0),
            "latest": latest_label,
        }

    equipment_summary = _status_summary(equipment_forms)
    chemical_summary = _status_summary(chemical_forms)

    today = datetime.utcnow().date()
    damage_with_action = sum(
        1 for form in damage_forms
        if (form.action_taken or "").strip()
    )
    damage_this_month = sum(
        1 for form in damage_forms
        if (
            (parsed := _parse_date_soft(form.date or "")) and
            parsed.month == today.month and
            parsed.year == today.year
        )
    )
    latest_damage = max(damage_forms, key=lambda form: form.id, default=None)

    form_cards = [
        {
            "title": "Equipment Release Forms",
            "description": "Requests for laboratory equipment and materials.",
            "href": url_for('view_equipment_forms'),
            "summary": equipment_summary,
            "stats": [
                ("Pending", equipment_summary["pending"], "pending"),
                ("Approved", equipment_summary["approved"], "approved"),
                ("Declined", equipment_summary["declined"], "declined"),
            ],
        },
        {
            "title": "Chemical Release Forms",
            "description": "Requests for chemical preparation and release.",
            "href": url_for('view_chemical_forms'),
            "summary": chemical_summary,
            "stats": [
                ("Pending", chemical_summary["pending"], "pending"),
                ("Approved", chemical_summary["approved"], "approved"),
                ("Declined", chemical_summary["declined"], "declined"),
            ],
        },
        {
            "title": "Damage Reports",
            "description": "Reported damaged materials and action records.",
            "href": url_for('view_damage_forms'),
            "summary": {
                "total": len(damage_forms),
                "latest": f"Record #{latest_damage.id}" if latest_damage else "No reports yet",
            },
            "stats": [
                ("With Action", damage_with_action, "approved"),
                ("This Month", damage_this_month, "pending"),
                ("Unresolved", len(damage_forms) - damage_with_action, "declined"),
            ],
        },
    ]

    return render_template('view_submitted_forms.html', form_cards=form_cards)

@app.route('/view-equipment-forms')
@login_required
@role_required(['admin'])
def view_equipment_forms():
    base = ReleaseForm.query.filter(ReleaseForm.status == 'approved').all()

    q = request.args.get('q', '').strip()
    month, year, month_i, year_i = _get_month_year_args()

    requests = _filter_equipment_request_groups(base, q=q, month=month_i, year=year_i)

    return render_template('submitted_equipment.html',
                           requests=requests,
                           q=q, month=month, year=year)

@app.route('/view-chemical-forms')
@login_required
@role_required(['admin'])
def view_chemical_forms():
    base = ChemicalForm.query.filter(ChemicalForm.status == 'approved').all()

    q = request.args.get('q', '').strip()
    month, year, month_i, year_i = _get_month_year_args()

    forms = _filter_forms(
        base,
        q=q,
        month=month_i,
        year=year_i,
        date_attr='date_needed',
        search_fields=['id', 'program', 'course_code', 'chemical_name', 'volume_needed', 'instructor', 'ref_code']
    )
    forms.sort(key=lambda f: (f.submitted_at or datetime.min, f.id), reverse=True)

    return render_template('submitted_chemical.html',
                           forms=forms,
                           q=q, month=month, year=year)

@app.route('/view-damage-forms')
@login_required
@role_required(['admin'])
def view_damage_forms():
    base = DamageForm.query.all()

    q = request.args.get('q', '').strip()
    month, year, month_i, year_i = _get_month_year_args()

    forms = _filter_forms(
        base,
        q=q,
        month=month_i,
        year=year_i,
        date_attr='date',
        search_fields=['id', 'name', 'material_name', 'specification', 'price', 'action_taken']
    )
    forms.sort(key=lambda f: f.id, reverse=True)

    return render_template('submitted_damage.html',
                           forms=forms,
                           q=q, month=month, year=year)

# -------------------------
# CSV Export -> admin (honor same filters)
# -------------------------
@app.route('/export-equipment-csv')
@login_required
@role_required(['admin'])
def export_equipment_csv():
    base = ReleaseForm.query.filter(ReleaseForm.status == 'approved').all()
    q = request.args.get('q', '').strip()
    month, year, month_i, year_i = _get_month_year_args()

    requests = _filter_equipment_request_groups(base, q=q, month=month_i, year=year_i)

    csv_data = [["Reference", "Program", "Course", "Items", "Item Count", "Total Qty", "Date Needed", "Time Needed", "Instructor", "Status"]]
    for req in requests:
        item_summary = "; ".join(
            f"{item.equipment or ''} x{item.qty or ''}".strip()
            for item in req["items"]
        )
        csv_data.append([
            req["request_ref"], req["program"], req["course"], item_summary,
            req["item_count"], req["total_qty"], req["date_needed"], req["time_needed"],
            req["instructor"], req["status"]
        ])
    csv_buffer = io.StringIO()
    csv.writer(csv_buffer).writerows(csv_data)
    return Response(csv_buffer.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment;filename=equipment_release_forms.csv"})

@app.route('/export-damage-csv')
@login_required
@role_required(['admin'])
def export_damage_csv():
    base = DamageForm.query.all()
    q = request.args.get('q', '').strip()
    month, year, month_i, year_i = _get_month_year_args()

    forms = _filter_forms(
        base, q=q, month=month_i, year=year_i,
        date_attr='date',
        search_fields=['id', 'name', 'material_name', 'specification', 'price', 'action_taken']
    )

    csv_data = [["ID", "Name", "Material", "Specification", "Price", "Action Taken", "Date"]]
    for form in forms:
        csv_data.append([form.id, form.name, form.material_name, form.specification, form.price, form.action_taken, form.date])
    csv_content = "\n".join([",".join(map(str, row)) for row in csv_data])
    return Response(csv_content, mimetype="text/csv",
                    headers={"Content-Disposition": "attachment;filename=damage_reports.csv"})

@app.route('/export-chemical-csv')
@login_required
@role_required(['admin'])
def export_chemical_csv():
    base = ChemicalForm.query.filter(ChemicalForm.status == 'approved').all()
    q = request.args.get('q', '').strip()
    month, year, month_i, year_i = _get_month_year_args()

    forms = _filter_forms(
        base, q=q, month=month_i, year=year_i,
        date_attr='date_needed',
        search_fields=['id', 'program', 'course_code', 'chemical_name', 'volume_needed', 'instructor', 'ref_code']
    )

    csv_data = [["ID", "Reference", "Program", "Course Code", "Chemical Name", "Volume Needed", "Instructor", "Status", "Date Needed"]]
    for form in forms:
        csv_data.append([
            form.id, form.ref_code or "", form.program, form.course_code,
            form.chemical_name, form.volume_needed, form.instructor, form.status, form.date_needed
        ])
    csv_content = "\n".join([",".join(map(str, row)) for row in csv_data])
    return Response(csv_content, mimetype="text/csv",
                    headers={"Content-Disposition": "attachment;filename=chemical_forms.csv"})

# -------------------------
# PDF Export -> admin (honor same filters)
# -------------------------
@app.route('/export-equipment-pdf')
@login_required
@role_required(['admin'])
def export_equipment_pdf():
    base = ReleaseForm.query.filter(ReleaseForm.status == 'approved').all()
    q = request.args.get('q', '').strip()
    month, year, month_i, year_i = _get_month_year_args()

    requests = _filter_equipment_request_groups(base, q=q, month=month_i, year=year_i)

    pdf = equipment_requests_to_pdf(
        requests,
        q=q,
        month=month,
        year=year,
        generated_at=datetime.utcnow()
    )
    filename = "equipment_release_forms.pdf"
    return Response(pdf, mimetype="application/pdf",
                    headers={"Content-Disposition": f"attachment; filename={filename}"})

@app.route('/export-chemical-pdf')
@login_required
@role_required(['admin'])
def export_chemical_pdf():
    base = ChemicalForm.query.filter(ChemicalForm.status == 'approved').all()
    q = request.args.get('q', '').strip()
    month, year, month_i, year_i = _get_month_year_args()

    forms = _filter_forms(
        base, q=q, month=month_i, year=year_i,
        date_attr='date_needed',
        search_fields=['id', 'program', 'course_code', 'chemical_name', 'volume_needed', 'instructor', 'ref_code']
    )
    forms.sort(key=lambda f: (f.submitted_at or datetime.min, f.id), reverse=True)

    html_str = render_template('pdf_chemical.html', forms=forms, q=q, month=month, year=year, generated_at=datetime.utcnow())
    pdf = html_string_to_pdf(html_str, base_url=request.url_root)
    filename = "chemical_release_forms.pdf"
    return Response(pdf, mimetype="application/pdf",
                    headers={"Content-Disposition": f"attachment; filename={filename}"})

@app.route('/export-damage-pdf')
@login_required
@role_required(['admin'])
def export_damage_pdf():
    base = DamageForm.query.all()
    q = request.args.get('q', '').strip()
    month, year, month_i, year_i = _get_month_year_args()

    forms = _filter_forms(
        base, q=q, month=month_i, year=year_i,
        date_attr='date',
        search_fields=['id', 'name', 'material_name', 'specification', 'price', 'action_taken']
    )
    forms.sort(key=lambda f: f.id, reverse=True)

    html_str = render_template('pdf_damage.html', forms=forms, q=q, month=month, year=year, generated_at=datetime.utcnow())
    pdf = html_string_to_pdf(html_str, base_url=request.url_root)
    filename = "damage_reports.pdf"
    return Response(pdf, mimetype="application/pdf",
                    headers={"Content-Disposition": f"attachment; filename={filename}"})

# -------------------------
# PREDICTIVE BOARD (Admin/Staff)
# -------------------------
@app.route('/predictive')
@login_required
@role_required(['admin', 'staff'])
def predictive_board():
    # Query params
    q = (request.args.get('q') or '').strip().lower()
    horizon_days = request.args.get('horizon', '').strip()
    try:
        horizon_days = int(horizon_days) if horizon_days else 30
        if horizon_days <= 0:
            horizon_days = 30
    except ValueError:
        horizon_days = 30

    recent_days = request.args.get('recent', '').strip()
    try:
        recent_days = int(recent_days) if recent_days else 90
        if recent_days <= 0:
            recent_days = 90
    except ValueError:
        recent_days = 90

    today = datetime.utcnow()
    window_start = today - timedelta(days=recent_days)

    # Collect usage from approved equipment forms
    usage = _collect_approved_equipment_usage()

    # Build item universe (inventory items + any items that appear in usage even if not in inventory)
    inv_by_name = {li.name: li for li in LabItem.query.all()}
    names = set(inv_by_name.keys()) | set(usage.keys())

    items_out = []
    total_forecast = 0
    low_stock_count = 0
    at_risk_count = 0

    # Monthly trend (overall) for last 6 months (equipment usage total qty)
    month_keys = _last_n_month_keys(6, today=today)
    overall_trend = {k: 0 for k in month_keys}
    per_item_trend = {name: {k: 0 for k in month_keys} for name in names}

    for name, pts in usage.items():
        for dt, qty in pts:
            key = f"{dt.year:04d}-{dt.month:02d}"
            if key in overall_trend:
                overall_trend[key] += qty
                per_item_trend[name][key] += qty

    # Build per-item forecast rows
    for name in sorted(names):
        # Search filter on name
        if q and q not in (name or "").lower():
            continue

        li = inv_by_name.get(name)
        stock = li.stock if li else 0

        pts = usage.get(name, [])
        pts_recent = [(dt, qty) for (dt, qty) in pts if dt >= window_start]
        daily = _daily_series_from_points(pts_recent, window_start, today) if pts_recent else {}
        last_90_total = sum(daily.values()) if daily else 0

        # ML forecast using scikit-learn
        forecast = ml_forecast_from_series(daily, horizon_days=horizon_days)

        # Reorder point from average demand
        reorder_point = reorder_point_from_series(daily, lead_time_days=7, safety_factor=1.2)

        status, badge = _status_from(stock, reorder_point, forecast)

        if stock <= 3:
            low_stock_count += 1
        if status in ("Reorder", "At Risk", "Stockout"):
            at_risk_count += 1
        total_forecast += forecast

        items_out.append({
            "name": name,
            "stock": stock,
            "last_window_total": last_90_total,
            "forecast": forecast,
            "reorder_point": reorder_point,
            "status": status,
            "badge": badge,
        })

    # Sort items: risk first then highest forecast
    risk_rank = {"Stockout": 3, "Reorder": 2, "At Risk": 1, "OK": 0}
    items_out.sort(key=lambda r: (risk_rank.get(r["status"], 0), r["forecast"]), reverse=True)

    # Predictive summary
    summary = {
        "total_items": len(items_out),
        "low_stock_count": low_stock_count,
        "at_risk_count": at_risk_count,
        "forecast_sum": total_forecast,
        "horizon_days": horizon_days,
        "recent_days": recent_days,
    }

    # Top 3 items by total trend over last 6 months for charts
    item_totals_6m = []
    for name in names:
        total6 = sum(per_item_trend.get(name, {}).get(k, 0) for k in month_keys)
        if total6 > 0:
            item_totals_6m.append((name, total6))
    item_totals_6m.sort(key=lambda x: x[1], reverse=True)
    top_items_for_chart = [n for (n, _) in item_totals_6m[:3]]

    # ----------- Top cards (global counts) -----------
    total_approved_equipment = ReleaseForm.query.filter(ReleaseForm.status == 'approved').count()
    total_approved_chemicals = ChemicalForm.query.filter(ChemicalForm.status == 'approved').count()
    active_borrowed = Equipment.query.filter(Equipment.is_returned == False).count()  # noqa: E712
    instr_eq = [f.instructor.strip() for f in ReleaseForm.query.filter_by(status='approved').all() if (f.instructor or '').strip()]
    instr_ch = [f.instructor.strip() for f in ChemicalForm.query.filter_by(status='approved').all() if (f.instructor or '').strip()]
    unique_borrowers = len(set(instr_eq + instr_ch))

    return render_template(
        'predictive_ml.html',
        summary=summary,
        items=items_out,
        months=month_keys,
        overall_trend=[overall_trend[k] for k in month_keys],
        per_item_trend={n: [per_item_trend[n][k] for k in month_keys] for n in top_items_for_chart},
        top_items_for_chart=top_items_for_chart,
        q=(request.args.get('q') or ''),
        horizon=str(horizon_days),
        recent=str(recent_days),
        # top cards
        total_approved_equipment=total_approved_equipment,
        total_approved_chemicals=total_approved_chemicals,
        active_borrowed=active_borrowed,
        unique_borrowers=unique_borrowers
    )

# -------- Optional JSON for predictive board --------
@app.route('/predictive-data')
@login_required
@role_required(['admin', 'staff'])
def predictive_data():
    tab = (request.args.get('tab') or 'equipment').strip().lower()
    q = (request.args.get('q') or '').strip().lower()

    # Top cards
    total_approved_equipment = ReleaseForm.query.filter(ReleaseForm.status == 'approved').count()
    total_approved_chemicals = ChemicalForm.query.filter(ChemicalForm.status == 'approved').count()
    active_borrowed = Equipment.query.filter(Equipment.is_returned == False).count()  # noqa: E712
    instr_eq = [f.instructor.strip() for f in ReleaseForm.query.filter_by(status='approved').all() if (f.instructor or '').strip()]
    instr_ch = [f.instructor.strip() for f in ChemicalForm.query.filter_by(status='approved').all() if (f.instructor or '').strip()]
    unique_borrowers = len(set(instr_eq + instr_ch))

    # Filters for table
    month, year, month_i, year_i = _get_month_year_args()

    rows = []
    if tab == 'chemicals':
        base = ChemicalForm.query.filter(ChemicalForm.status == 'approved').all()
        forms = _filter_forms(
            base, q=q, month=month_i, year=year_i,
            date_attr='date_needed',
            search_fields=['id', 'program', 'course_code', 'chemical_name', 'volume_needed', 'instructor', 'ref_code']
        )
        forms.sort(key=lambda f: (f.submitted_at or datetime.min, f.id), reverse=True)
        for f in forms:
            rows.append({
                "id": f.id,
                "ref": f.ref_code or "",
                "program": f.program,
                "course": f.course_code,
                "name": f.chemical_name,
                "qty": f.volume_needed,
                "date_needed": f.date_needed,
                "instructor": f.instructor
            })
    else:
        base = ReleaseForm.query.filter(ReleaseForm.status == 'approved').all()
        forms = _filter_forms(
            base, q=q, month=month_i, year=year_i,
            date_attr='date_needed',
            search_fields=['id', 'program', 'course', 'equipment', 'qty', 'instructor', 'specs', 'ref_code']
        )
        forms.sort(key=lambda f: (f.submitted_at or datetime.min, f.id), reverse=True)
        for f in forms:
            rows.append({
                "id": f.id,
                "ref": f.ref_code or "",
                "program": f.program,
                "course": f.course,
                "name": f.equipment,
                "qty": f.qty,
                "date_needed": f.date_needed,
                "instructor": f.instructor
            })

    # 6-month trends
    month_keys = _last_n_month_keys(6)
    # Equipment trend by approved quantity
    eq_per_month = {k: 0 for k in month_keys}
    for f in ReleaseForm.query.filter_by(status='approved').all():
        dt = _parse_date_soft(f.date_needed or "")
        if not dt:
            continue
        key = f"{dt.year:04d}-{dt.month:02d}"
        if key in eq_per_month:
            try:
                eq_per_month[key] += int(f.qty)
            except Exception:
                eq_per_month[key] += 0

    # Chemical trend by approved count
    ch_per_month = {k: 0 for k in month_keys}
    for f in ChemicalForm.query.filter_by(status='approved').all():
        dt = _parse_date_soft(f.date_needed or "")
        if not dt:
            continue
        key = f"{dt.year:04d}-{dt.month:02d}"
        if key in ch_per_month:
            ch_per_month[key] += 1

    # All LabItem Inventory with low stock flag
    lab_inventory = []
    try:
        items = LabItem.query.all()
        for item in items:
            lab_inventory.append({
                "name": item.name,
                "stock": item.stock,
                "low_stock": item.stock <= 3
            })
    except Exception as e:
        print(f"Error fetching lab inventory: {e}")
        lab_inventory = []

    return jsonify({
        "cards": {
            "total_approved_equipment": total_approved_equipment,
            "total_approved_chemicals": total_approved_chemicals,
            "active_borrowed": active_borrowed,
            "unique_borrowers": unique_borrowers
        },
        "table": {
            "tab": tab,
            "rows": rows
        },
        "trends": {
            "months": month_keys,
            "equipment": [eq_per_month[k] for k in month_keys],
            "chemicals": [ch_per_month[k] for k in month_keys]
        },
        "lab_inventory": lab_inventory
    })

# Export Predictive CSV
@app.route('/export-predictive-csv')
@login_required
@role_required(['admin', 'staff'])
def export_predictive_csv():
    q = (request.args.get('q') or '').strip().lower()
    try:
        horizon_days = int(request.args.get('horizon', '30'))
    except ValueError:
        horizon_days = 30
    try:
        recent_days = int(request.args.get('recent', '90'))
    except ValueError:
        recent_days = 90

    today = datetime.utcnow()
    window_start = today - timedelta(days=recent_days)
    usage = _collect_approved_equipment_usage()
    inv_by_name = {li.name: li for li in LabItem.query.all()}
    names = set(inv_by_name.keys()) | set(usage.keys())

    rows = [["Item", "Stock", f"Last_{recent_days}d_Usage", f"Forecast_{horizon_days}d", "Reorder_Point", "Status"]]
    for name in sorted(names):
        if q and q not in (name or "").lower():
            continue
        stock = (inv_by_name.get(name).stock if inv_by_name.get(name) else 0)
        pts_recent = [(dt, qty) for (dt, qty) in usage.get(name, []) if dt >= window_start]
        daily = _daily_series_from_points(pts_recent, window_start, today) if pts_recent else {}
        last_total = sum(daily.values()) if daily else 0
        forecast, rp = _forecast_simple(daily, horizon_days=horizon_days, lead_time_days=7)
        status, _ = _status_from(stock, rp, forecast)
        rows.append([name, stock, last_total, forecast, rp, status])

    csv_content = "\n".join([",".join(map(str, row)) for row in rows])
    return Response(csv_content, mimetype="text/csv",
                    headers={"Content-Disposition": "attachment;filename=predictive_board.csv"})

# Export Predictive PDF
@app.route('/export-predictive-pdf')
@login_required
@role_required(['admin', 'staff'])
def export_predictive_pdf():
    q = (request.args.get('q') or '').strip().lower()
    try:
        horizon_days = int(request.args.get('horizon', '30'))
    except ValueError:
        horizon_days = 30
    try:
        recent_days = int(request.args.get('recent', '90'))
    except ValueError:
        recent_days = 90

    # Recompute data (same as in /predictive)
    today = datetime.utcnow()
    window_start = today - timedelta(days=recent_days)
    usage = _collect_approved_equipment_usage()
    inv_by_name = {li.name: li for li in LabItem.query.all()}
    names = set(inv_by_name.keys()) | set(usage.keys())

    items_out = []
    total_forecast = 0
    low_stock_count = 0
    at_risk_count = 0
    for name in sorted(names):
        if q and q not in (name or "").lower():
            continue
        li = inv_by_name.get(name)
        stock = li.stock if li else 0
        pts_recent = [(dt, qty) for (dt, qty) in usage.get(name, []) if dt >= window_start]
        daily = _daily_series_from_points(pts_recent, window_start, today) if pts_recent else {}
        last_total = sum(daily.values()) if daily else 0
        forecast, rp = _forecast_simple(daily, horizon_days=horizon_days, lead_time_days=7)
        status, badge = _status_from(stock, rp, forecast)
        if stock <= 3:
            low_stock_count += 1
        if status in ("Reorder", "At Risk", "Stockout"):
            at_risk_count += 1
        total_forecast += forecast
        items_out.append({
            "name": name, "stock": stock, "last_window_total": last_total,
            "forecast": forecast, "reorder_point": rp, "status": status, "badge": badge
        })

    items_out.sort(key=lambda r: ({"Stockout": 3, "Reorder": 2, "At Risk": 1, "OK": 0}.get(r["status"], 0), r["forecast"]), reverse=True)
    summary = {
        "total_items": len(items_out),
        "low_stock_count": low_stock_count,
        "at_risk_count": at_risk_count,
        "forecast_sum": total_forecast,
        "horizon_days": horizon_days,
        "recent_days": recent_days,
    }

    html_str = render_template(
        'pdf_predictive.html',
        summary=summary,
        items=items_out,
        generated_at=datetime.utcnow()
    )
    pdf = html_string_to_pdf(html_str, base_url=request.url_root)
    return Response(pdf, mimetype="application/pdf",
                    headers={"Content-Disposition": "attachment; filename=predictive_board.pdf"})

from datetime import datetime, date  # make sure this is at the top

@app.route('/schedule')
@login_required
@role_required(['staff', 'admin'])
def equipment_schedule():
    # Show scheduled equipment and chemical requests that are still active in workflow.
    request_target = (request.args.get('request_ref') or '').strip()

    grouped = {}
    for req in _scheduled_request_groups_for_role(
        _normalize_legacy(session.get('role')),
        session.get('user_id'),
        include_past=True
    ):
        dt = _parse_date_soft(req["date_needed"] or "")
        if not dt:
            continue
        grouped.setdefault(dt.date().isoformat(), []).append(req)

    return render_template('schedule.html', grouped=grouped, request_target=request_target)


# Calendar events API for FullCalendar
@app.route('/calendar-events', methods=['GET'])
@login_required
def calendar_events():
    """Return grouped equipment and chemical requests as FullCalendar event objects."""
    role = _normalize_legacy(session.get('role'))
    requests = _scheduled_request_groups_for_role(role, session.get('user_id'), include_past=True)
    events = []

    def _date_to_iso(s: str):
        if not s:
            return None
        s = s.strip()
        dt = _parse_date_soft(s)
        if dt:
            return dt.date().isoformat()
        return None

    for req in requests:
        representative = req["representative"]
        request_type = req["request_type"]
        descriptor = req["subject"]
        time_needed = req["time_needed"] or ""
        item_count = len(req["items"])
        count_label = f"{item_count} item{'s' if item_count != 1 else ''}"

        start = _date_to_iso(req["date_needed"])
        if not start:
            continue

        event_url = _request_receipt_url(req, request_type)

        ev = {
            "id": f"{request_type}-{representative.id}",
            "title": " | ".join(part for part in (request_type.title(), descriptor, time_needed, count_label) if part),
            "url": event_url,
            "allDay": True,
        }
        if start:
            ev["start"] = start
        ev["extendedProps"] = {
            "request_ref": req["request_ref"],
            "request_type": request_type,
            "status": req["status"],
            "time_needed": time_needed,
            "item_count": item_count,
            "subject": descriptor,
        }

        events.append(ev)

    return jsonify(events)


@app.route('/calendar')
@login_required
def calendar_view():
    """Render the FullCalendar page. Protected by login."""
    return render_template('calendar.html')

# -------------------------
# User Management -> admin
# -------------------------
@app.route('/user-management')
@login_required
@role_required(['admin'])
def user_management():
    users = User.query.order_by(User.id.asc()).all()
    return render_template('user_management.html', users=users)

@app.route('/update-role', methods=['POST'])
@login_required
@role_required(['admin'])
def update_role():
    """
    Inline role update from the User Management table.
    Prevents: self-demotion/edit; and ensures at least one admin remains.
    """
    try:
        user_id = int(request.form.get('user_id', '0'))
    except ValueError:
        flash("Invalid user id.", "danger")
        return redirect(url_for('user_management'))

    new_role = (request.form.get('role') or '').strip().lower()
    if new_role not in ['admin', 'staff', 'faculty']:
        flash("Invalid role selected.", "danger")
        return redirect(url_for('user_management'))

    # Prevent changing your own role
    if user_id == session.get('user_id'):
        flash("You cannot change your own role.", "danger")
        return redirect(url_for('user_management'))

    user = User.query.get_or_404(user_id)

    # If demoting an admin, ensure at least one admin will remain
    if user.role == 'admin' and new_role != 'admin':
        remaining_admins = User.query.filter(User.role == 'admin', User.id != user.id).count()
        if remaining_admins == 0:
            flash("Action blocked: cannot demote the last remaining admin.", "danger")
            return redirect(url_for('user_management'))

    user.role = new_role
    db.session.commit()
    flash(f"Updated role for '{user.username}' to {new_role.title()}.", "success")
    return redirect(url_for('user_management'))

@app.route('/migrate-usernames', methods=['POST'])
@login_required
@role_required(['admin'])
def migrate_usernames():
    """
    Migrate all existing usernames to lowercase and remove spaces.
    """
    try:
        users = User.query.all()
        updated_count = 0
        
        for user in users:
            # Create normalized username: lowercase and no spaces
            normalized_username = user.username.lower().replace(' ', '')
            
            # Only update if it changed
            if normalized_username != user.username:
                user.username = normalized_username
                updated_count += 1
        
        db.session.commit()
        print(f"Migrated {updated_count} usernames to lowercase with no spaces")
        flash(f"Successfully migrated {updated_count} usernames to lowercase with no spaces.", "success")
    except Exception as e:
        print(f"Error during username migration: {e}")
        flash(f"Error during migration: {e}", "danger")
    
    return redirect(url_for('user_management'))

@app.route('/delete-suggestion/<field>/<value>', methods=['POST'])
@login_required
def delete_suggestion(field, value):
    """
    Delete a specific program/subject/grade_year_level value from ReleaseForm table.
    Removes all records where the specified field matches the value exactly.
    Requires login (accepts any authenticated user).
    """
    try:
        field = field.strip().lower()
        value = value.strip()
        
        # Validate field name
        if field not in ['program', 'course', 'section']:
            return jsonify({"error": "Invalid field specified"}), 400
        
        if not value:
            return jsonify({"error": "Value to delete cannot be empty"}), 400
        
        # Map field names to ReleaseForm attributes
        field_map = {
            'program': ReleaseForm.program,
            'course': ReleaseForm.course,
            'section': ReleaseForm.section
        }
        
        # Delete records matching the field and value
        deleted_count = db.session.query(ReleaseForm).filter(
            field_map[field] == value
        ).delete()
        
        db.session.commit()
        print(f"Deleted {deleted_count} ReleaseForm records where {field}='{value}'")
        
        return jsonify({
            "success": True,
            "message": f"Successfully deleted {deleted_count} suggestion(s) for '{value}'.",
            "deleted_count": deleted_count
        }), 200
    except Exception as e:
        db.session.rollback()
        print(f"Error deleting suggestion: {e}")
        return jsonify({"error": f"Error deleting suggestion: {str(e)}"}), 500

# -------------------------
# Borrowed equipment list -> staff/admin
# -------------------------
@app.route('/borrowed-equipment')
@login_required
@role_required(['staff', 'admin'])
def borrowed_equipment():
    items = Equipment.query.filter_by(is_returned=False).all()
    notifications = _get_notifications()
    highlight_id = request.args.get('highlight', '').strip()
    return render_template('borrowed_equipment.html', items=items, notifications=notifications, highlight_id=highlight_id)

@app.route('/inventory/suggest')
@login_required
def inventory_suggest():
    """
    Return up to 10 equipment suggestions matching ?q=...
    Includes zero-stock items; sorts in-stock first, then name.
    JSON: [{name: "...", stock: 3}, ...]
    """
    q = (request.args.get('q') or '').strip().lower()
    items = LabItem.query.all()

    def matches(li):
        if not q:
            return True
        return q in (li.name or '').lower()

    filtered = [li for li in items if matches(li)]

    # sort: in-stock first (stock>0), then alphabetically
    filtered.sort(key=lambda li: ((li.stock or 0) <= 0, (li.name or '').lower()))

    # cap results
    out = [{"name": li.name, "stock": int(li.stock or 0)} for li in filtered[:10]]
    return jsonify(out)

def _get_notifications():
    """Helper function to get notifications for the current user"""
    if not session.get('user_id'):
        return []
    
    role = _normalize_legacy(session.get('role'))
    notifications = []
    
    if role in ['staff', 'admin']:
        notifications.extend(_staff_inventory_notifications())
    elif role == 'faculty':
        notifications.extend(_faculty_request_decision_notifications(session.get('user_id')))
    
    return _dedupe_notifications(notifications)

@app.context_processor
def inject_notifications():
    """Inject notifications into all templates automatically"""
    notifications = _get_notifications()
    return {'notifications': notifications}

if __name__ == '__main__':
    app.run(debug=True)
