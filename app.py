from flask import Flask, render_template, request, redirect, session, url_for, Response, flash, abort
from models import db, Equipment, ReleaseForm, LabItem, DamageForm, ChemicalForm, User
from rules import check_overdue_items, check_low_stock
from datetime import datetime
from functools import wraps
from uuid import uuid4

app = Flask(__name__)
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///database.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.secret_key = 'your_secret_key'  # Replace with a secure random key
db.init_app(app)

with app.app_context():
    db.create_all()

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
                # allow int fields
                if val is None:
                    continue
                hay.append(str(val))
            if qnorm not in " ".join(hay).lower():
                continue

        out.append(f)
    return out

def _get_month_year_args():
    """Utility to parse month/year from query string safely."""
    month = request.args.get('month', '').strip()
    year = request.args.get('year', '').strip()
    month_i = int(month) if month.isdigit() and 1 <= int(month) <= 12 else None
    year_i = int(year) if year.isdigit() and 1900 <= int(year) <= 2100 else None
    return month, year, month_i, year_i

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

    # Overdue equipment (only items not returned)
    items = Equipment.query.filter_by(is_returned=False).all()
    overdue_alerts = check_overdue_items(items)

    # Low stock inventory alerts (threshold 3)
    lab_items = LabItem.query.all()
    low_stock_alerts = check_low_stock(lab_items, threshold=3)

    return render_template(
        'main_menu.html',
        role=role,
        overdue_alerts=overdue_alerts,
        low_stock_alerts=low_stock_alerts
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
        username = request.form['username'].strip()
        password = request.form['password']
        user = User.query.filter_by(username=username).first()
        if user and user.check_password(password):
            session['user_id'] = user.id
            session['role'] = _normalize_legacy(getattr(user, 'role', None))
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
        faculty_number = request.form.get('faculty_number', '').strip()
        password = request.form.get('password', '')

        # Basic validation
        if not email or not username or not password:
            flash("Email, Username, and Password are required.", "danger")
            return render_template('register.html')

        if User.query.filter_by(username=username).first():
            flash("Username already taken.", "danger")
            return render_template('register.html')

        if User.query.filter_by(email=email).first():
            flash("Email already registered.", "danger")
            return render_template('register.html')

        # Create user as FACULTY by default (safe)
        user = User(username=username, email=email, faculty_number=faculty_number, role='faculty')
        user.set_password(password)
        db.session.add(user)
        db.session.commit()

        flash("Registration successful. You can now log in.", "success")
        return redirect(url_for('login'))

    return render_template('register.html')

@app.route('/logout')
def logout():
    session.pop('user_id', None)
    session.pop('role', None)
    return redirect(url_for('login'))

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

    return redirect('/main')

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
@app.route('/release-form', methods=['GET', 'POST'])
@login_required
@role_required(['faculty'])
def release_form():
    if request.method == 'POST':
        if not request.form['program'] or not request.form['course'] or not request.form['equipment']:
            flash("Program, Course, and Equipment are required fields.", "danger")
            return redirect('/release-form')

        if not request.form['qty'].isdigit() or int(request.form['qty']) <= 0:
            flash("Quantity must be a positive number.", "danger")
            return redirect('/release-form')

        qty = int(request.form['qty'])
        equipment_name = request.form['equipment']

        # Do NOT deduct stock or create Equipment rows here anymore.
        # Create the request as 'pending' for staff approval.
        form = ReleaseForm(
            program=request.form['program'],
            course=request.form['course'],
            title=request.form['title'],
            section=request.form['section'],
            description=request.form['description'],
            activity_no=request.form['activity_no'],
            schedule=request.form['schedule'],
            group_count=request.form['group_count'],
            date_needed=request.form['date_needed'],
            instructor=request.form['instructor'],
            instructor_signature=request.form['instructor_signature'],
            qty=qty,  # model stores as string, but we keep value numeric for logic elsewhere
            equipment=equipment_name,
            specs=request.form['specs'],
            received_by=request.form['received_by'],
            received_date=request.form['received_date'],
            returned_to=request.form['returned_to'],
            return_date=request.form['return_date'],
            released_to=request.form['released_to'],
            release_date=request.form['release_date'],
            status='pending',
            submitted_at=datetime.utcnow(),
            ref_code=make_ref('ERF'),
            submitted_by=session.get('user_id')
        )
        db.session.add(form)
        db.session.commit()
        flash(f"Request submitted for staff approval. Reference: {form.ref_code}", "success")
        return redirect('/main')

    return render_template('release_form.html')

# -------------------------
# Inventory (LabItem) -> staff/admin
# -------------------------
@app.route('/inventory')
@login_required
@role_required(['staff', 'admin'])
def view_inventory():
    items = LabItem.query.all()
    return render_template('inventory.html', items=items)

@app.route('/inventory/add', methods=['GET', 'POST'])
@login_required
@role_required(['staff', 'admin'])
def add_lab_item():
    if request.method == 'POST':
        name = request.form['name'].strip()
        stock = request.form['stock']
        description = request.form['description']

        if not name or not stock.isdigit() or int(stock) < 0:
            flash("Valid name and stock count are required.", "danger")
            return redirect('/inventory/add')

        item = LabItem(name=name, stock=int(stock), description=description)
        db.session.add(item)
        db.session.commit()
        return redirect('/inventory')
    return render_template('inventory_form.html', mode='Add', item=None)

@app.route('/inventory/edit/<int:item_id>', methods=['GET', 'POST'])
@login_required
@role_required(['staff', 'admin'])
def edit_lab_item(item_id):
    item = LabItem.query.get_or_404(item_id)
    if request.method == 'POST':
        name = request.form['name'].strip()
        stock = request.form['stock']
        description = request.form['description']

        if not name or not stock.isdigit() or int(stock) < 0:
            flash("Valid name and stock count are required.", "danger")
            return redirect(f'/inventory/edit/{item.id}')

        item.name = name
        item.stock = int(stock)
        item.description = description
        db.session.commit()
        return redirect('/inventory')
    return render_template('inventory_form.html', mode='Edit', item=item)

# -------------------------
# Chemical Release Form (faculty) -> submit as "pending"
# -------------------------
@app.route('/chemical-release-form', methods=['GET', 'POST'])
@login_required
@role_required(['faculty'])
def chemical_release_form():
    if request.method == 'POST':
        if not request.form['program'] or not request.form['course_code'] or not request.form['chemical_name']:
            flash("Program, Course Code, and Chemical Name are required.", "danger")
            return redirect('/chemical-release-form')

        if not request.form['volume_needed'].isdigit() or int(request.form['volume_needed']) <= 0:
            flash("Volume needed must be a positive number.", "danger")
            return redirect('/chemical-release-form')

        form = ChemicalForm(
            program=request.form['program'],
            course_code=request.form['course_code'],
            title=request.form['title'],
            section=request.form['section'],
            course_description=request.form['course_description'],
            activity_no=request.form['activity_no'],
            schedule=request.form['schedule'],
            group_count=request.form['group_count'],
            date_needed=request.form['date_needed'],
            instructor=request.form['instructor'],
            instructor_signature=request.form['instructor_signature'],
            chemical_name=request.form['chemical_name'],
            formula=request.form['formula'],
            concentration=request.form['concentration'],
            is_concentrated=request.form['is_concentrated'],
            volume_needed=request.form['volume_needed'],
            instructions=request.form['instructions'],
            remarks=request.form['remarks'],
            received_by=request.form['received_by'],
            received_date=request.form['received_date'],
            returned_to=request.form['returned_to'],
            returned_date=request.form['returned_date'],
            released_to=request.form['released_to'],
            released_date=request.form['released_date'],
            status='pending',
            submitted_at=datetime.utcnow(),
            ref_code=make_ref('CRF'),
            submitted_by=session.get('user_id')
        )
        db.session.add(form)
        db.session.commit()
        flash(f"Chemical request submitted for staff approval. Reference: {form.ref_code}", "success")
        return redirect('/main')
    return render_template('chemical_form.html')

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
    pending_equipment = ReleaseForm.query.filter_by(status='pending').order_by(ReleaseForm.submitted_at.asc()).all()
    pending_chemical = ChemicalForm.query.filter_by(status='pending').order_by(ChemicalForm.submitted_at.asc()).all()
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

    # Check stock availability BEFORE approval
    try:
        qty = int(form.qty)
    except (TypeError, ValueError):
        qty = 0
    if qty <= 0:
        flash("Invalid quantity on the request.", "danger")
        return redirect(url_for('approvals_dashboard'))

    lab_item = LabItem.query.filter_by(name=form.equipment).first()
    if not lab_item or lab_item.stock < qty:
        available = lab_item.stock if lab_item else 0
        flash(f"Not enough stock for {form.equipment}. Available: {available}, requested: {qty}.", "danger")
        return redirect(url_for('approvals_dashboard'))

    # Deduct stock
    lab_item.stock -= qty

    # Create Equipment checkout rows
    checkout_time = datetime.utcnow()
    for _ in range(qty):
        equipment_checkout = Equipment(
            name=form.equipment,
            checked_out_by=form.instructor or "Unknown",
            checked_out_at=checkout_time,
            is_returned=False
        )
        db.session.add(equipment_checkout)

    # Mark approved + stamp decider
    form.status = 'approved'
    form.decided_by = session.get('user_id')
    form.decided_at = datetime.utcnow()
    db.session.commit()

    flash(f"Approved equipment request {form.ref_code} and deducted {qty} from inventory.", "success")
    return redirect(url_for('approvals_dashboard'))

@app.route('/approvals/equipment/<int:form_id>/decline', methods=['POST'])
@login_required
@role_required(['staff'])
def decline_equipment(form_id):
    form = ReleaseForm.query.get_or_404(form_id)
    if form.status != 'pending':
        flash("This request is not pending.", "warning")
        return redirect(url_for('approvals_dashboard'))

    reason = (request.form.get('reason') or '').strip()
    form.status = 'declined'
    form.decided_by = session.get('user_id')
    form.decided_at = datetime.utcnow()
    db.session.commit()
    flash(f"Declined equipment request {form.ref_code}." + (f" Reason: {reason}" if reason else ""), "warning")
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

    # No chemical stock model yet; just mark approved.
    form.status = 'approved'
    form.decided_by = session.get('user_id')
    form.decided_at = datetime.utcnow()
    db.session.commit()
    flash(f"Approved chemical request {form.ref_code}.", "success")
    return redirect(url_for('approvals_dashboard'))

@app.route('/approvals/chemical/<int:form_id>/decline', methods=['POST'])
@login_required
@role_required(['staff'])
def decline_chemical(form_id):
    form = ChemicalForm.query.get_or_404(form_id)
    if form.status != 'pending':
        flash("This request is not pending.", "warning")
        return redirect(url_for('approvals_dashboard'))

    reason = (request.form.get('reason') or '').strip()
    form.status = 'declined'
    form.decided_by = session.get('user_id')
    form.decided_at = datetime.utcnow()
    db.session.commit()
    flash(f"Declined chemical request {form.ref_code}." + (f" Reason: {reason}" if reason else ""), "warning")
    return redirect(url_for('approvals_dashboard'))

# -------------------------
# Faculty: My Requests + Receipts
# -------------------------
@app.route('/my-requests')
@login_required
@role_required(['faculty'])
def my_requests():
    uid = session.get('user_id')
    # Forms the current faculty submitted (new fields added in models)
    equipment_reqs = ReleaseForm.query.filter_by(submitted_by=uid).order_by(ReleaseForm.submitted_at.desc()).all()
    chemical_reqs = ChemicalForm.query.filter_by(submitted_by=uid).order_by(ChemicalForm.submitted_at.desc()).all()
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
    # Allow if owner (faculty) or staff/admin
    owner_id = form.submitted_by or 0
    if not _can_view_receipt(owner_id):
        abort(403)
    return render_template('receipt_equipment.html', form=form)

@app.route('/receipt/chemical/<int:form_id>')
@login_required
def receipt_chemical(form_id):
    form = ChemicalForm.query.get_or_404(form_id)
    owner_id = form.submitted_by or 0
    if not _can_view_receipt(owner_id):
        abort(403)
    return render_template('receipt_chemical.html', form=form)

# -------------------------
# View Submitted Forms -> admin
# (now with search + month/year filters; only APPROVED records)
# -------------------------
@app.route('/view-submitted-forms')
@login_required
@role_required(['admin'])
def view_submitted_forms():
    return render_template('view_submitted_forms.html')

@app.route('/view-equipment-forms')
@login_required
@role_required(['admin'])
def view_equipment_forms():
    # Base: approved only
    base = ReleaseForm.query.filter(ReleaseForm.status == 'approved').all()

    # Filters
    q = request.args.get('q', '').strip()
    month, year, month_i, year_i = _get_month_year_args()

    forms = _filter_forms(
        base,
        q=q,
        month=month_i,
        year=year_i,
        date_attr='date_needed',
        search_fields=['id', 'program', 'course', 'equipment', 'qty', 'instructor', 'specs', 'ref_code']
    )

    # Show newest first (by submitted_at if present; else by id)
    forms.sort(key=lambda f: (f.submitted_at or datetime.min, f.id), reverse=True)

    return render_template('submitted_equipment.html',
                           forms=forms,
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
    # Damage forms have no approval flow; show all
    base = DamageForm.query.all()

    q = request.args.get('q', '').strip()
    month, year, month_i, year_i = _get_month_year_args()

    # For date, we’ll reuse the 'date' field
    forms = _filter_forms(
        base,
        q=q,
        month=month_i,
        year=year_i,
        date_attr='date',
        search_fields=['id', 'name', 'material_name', 'specification', 'price', 'action_taken']
    )
    # no submitted_at; sort by id desc as a simple proxy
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

    forms = _filter_forms(
        base, q=q, month=month_i, year=year_i,
        date_attr='date_needed',
        search_fields=['id', 'program', 'course', 'equipment', 'qty', 'instructor', 'specs', 'ref_code']
    )

    csv_data = [["ID", "Reference", "Program", "Course", "Equipment", "Qty", "Date Needed", "Instructor", "Status"]]
    for form in forms:
        csv_data.append([
            form.id, form.ref_code or "", form.program, form.course, form.equipment,
            form.qty, form.date_needed, form.instructor, form.status
        ])
    csv_content = "\n".join([",".join(map(str, row)) for row in csv_data])
    return Response(csv_content, mimetype="text/csv",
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
    try:
        from weasyprint import HTML
    except Exception as e:
        flash(f"WeasyPrint not available: {e}", "danger")
        return redirect(url_for('view_equipment_forms'))

    base = ReleaseForm.query.filter(ReleaseForm.status == 'approved').all()
    q = request.args.get('q', '').strip()
    month, year, month_i, year_i = _get_month_year_args()

    forms = _filter_forms(
        base, q=q, month=month_i, year=year_i,
        date_attr='date_needed',
        search_fields=['id', 'program', 'course', 'equipment', 'qty', 'instructor', 'specs', 'ref_code']
    )
    forms.sort(key=lambda f: (f.submitted_at or datetime.min, f.id), reverse=True)

    html_str = render_template('pdf_equipment.html', forms=forms, q=q, month=month, year=year, generated_at=datetime.utcnow())
    pdf = HTML(string=html_str, base_url=request.url_root).write_pdf()
    filename = "equipment_release_forms.pdf"
    return Response(pdf, mimetype="application/pdf",
                    headers={"Content-Disposition": f"attachment; filename={filename}"})

@app.route('/export-chemical-pdf')
@login_required
@role_required(['admin'])
def export_chemical_pdf():
    try:
        from weasyprint import HTML
    except Exception as e:
        flash(f"WeasyPrint not available: {e}", "danger")
        return redirect(url_for('view_chemical_forms'))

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
    pdf = HTML(string=html_str, base_url=request.url_root).write_pdf()
    filename = "chemical_release_forms.pdf"
    return Response(pdf, mimetype="application/pdf",
                    headers={"Content-Disposition": f"attachment; filename={filename}"})

@app.route('/export-damage-pdf')
@login_required
@role_required(['admin'])
def export_damage_pdf():
    try:
        from weasyprint import HTML
    except Exception as e:
        flash(f"WeasyPrint not available: {e}", "danger")
        return redirect(url_for('view_damage_forms'))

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
    pdf = HTML(string=html_str, base_url=request.url_root).write_pdf()
    filename = "damage_reports.pdf"
    return Response(pdf, mimetype="application/pdf",
                    headers={"Content-Disposition": f"attachment; filename={filename}"})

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

# -------------------------
# Borrowed equipment list -> staff/admin
# -------------------------
@app.route('/borrowed-equipment')
@login_required
@role_required(['staff', 'admin'])
def borrowed_equipment():
    items = Equipment.query.filter_by(is_returned=False).all()
    return render_template('borrowed_equipment.html', items=items)

if __name__ == '__main__':
    app.run(debug=True)
