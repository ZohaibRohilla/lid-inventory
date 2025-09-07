from flask import Flask, render_template, request, redirect, session, url_for, Response, flash
from models import db, Equipment, ReleaseForm, LabItem, DamageForm, ChemicalForm, User
from rules import check_overdue_items, check_low_stock
from datetime import datetime
from functools import wraps

app = Flask(__name__)
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///database.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.secret_key = 'your_secret_key'  # Replace with a secure random key
db.init_app(app)

with app.app_context():
    db.create_all()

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

def _normalize_legacy(role):
    if role == 'lid_head':
        return 'admin'
    if role == 'lab_staff':
        return 'staff'
    return role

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

        # Everything in UTC (naive)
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
        item.returned_at = datetime.utcnow()  # UTC naive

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
# Release Form (faculty creates requests) -> faculty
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

        # --- Deduct stock first (validate availability) ---
        lab_item = LabItem.query.filter_by(name=equipment_name).first()
        if lab_item:
            if lab_item.stock >= qty:
                lab_item.stock -= qty
            else:
                flash(f"Not enough stock for {equipment_name}. Only {lab_item.stock} left.", "danger")
                return redirect('/release-form')

        # --- Save the Release Form ---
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
            qty=qty,
            equipment=equipment_name,
            specs=request.form['specs'],
            received_by=request.form['received_by'],
            received_date=request.form['received_date'],
            returned_to=request.form['returned_to'],
            return_date=request.form['return_date'],
            released_to=request.form['released_to'],
            release_date=request.form['release_date']
        )
        db.session.add(form)

        # --- Track checkout for overdue alerts ---
        # Create one Equipment row per unit borrowed
        checkout_time = datetime.utcnow()  # UTC naive
        for _ in range(qty):
            equipment_checkout = Equipment(
                name=equipment_name,
                checked_out_by=request.form['instructor'],
                checked_out_at=checkout_time,
                is_returned=False
            )
            db.session.add(equipment_checkout)

        db.session.commit()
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
# Chemical Release Form -> faculty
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
            released_date=request.form['released_date']
        )
        db.session.add(form)
        db.session.commit()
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
# View Submitted Forms -> admin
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
    forms = ReleaseForm.query.all()
    return render_template('submitted_equipment.html', forms=forms)

@app.route('/view-chemical-forms')
@login_required
@role_required(['admin'])
def view_chemical_forms():
    forms = ChemicalForm.query.all()
    return render_template('submitted_chemical.html', forms=forms)

@app.route('/view-damage-forms')
@login_required
@role_required(['admin'])
def view_damage_forms():
    forms = DamageForm.query.all()
    return render_template('submitted_damage.html', forms=forms)

# -------------------------
# CSV Export -> admin
# -------------------------
@app.route('/export-equipment-csv')
@login_required
@role_required(['admin'])
def export_equipment_csv():
    forms = ReleaseForm.query.all()
    csv_data = [["ID", "Program", "Course", "Equipment", "Qty", "Date Needed", "Instructor"]]
    for form in forms:
        csv_data.append([form.id, form.program, form.course, form.equipment, form.qty, form.date_needed, form.instructor])
    csv_content = "\n".join([",".join(map(str, row)) for row in csv_data])
    return Response(csv_content, mimetype="text/csv",
                    headers={"Content-Disposition": "attachment;filename=equipment_release_forms.csv"})

@app.route('/export-damage-csv')
@login_required
@role_required(['admin'])
def export_damage_csv():
    forms = DamageForm.query.all()
    csv_data = [["ID", "Name", "Material", "Specification", "Price", "Action Taken"]]
    for form in forms:
        csv_data.append([form.id, form.name, form.material_name, form.specification, form.price, form.action_taken])
    csv_content = "\n".join([",".join(map(str, row)) for row in csv_data])
    return Response(csv_content, mimetype="text/csv",
                    headers={"Content-Disposition": "attachment;filename=damage_reports.csv"})

@app.route('/export-chemical-csv')
@login_required
@role_required(['admin'])
def export_chemical_csv():
    forms = ChemicalForm.query.all()
    csv_data = [["ID", "Program", "Course Code", "Chemical Name", "Volume Needed", "Instructor"]]
    for form in forms:
        csv_data.append([form.id, form.program, form.course_code, form.chemical_name, form.volume_needed, form.instructor])
    csv_content = "\n".join([",".join(map(str, row)) for row in csv_data])
    return Response(csv_content, mimetype="text/csv",
                    headers={"Content-Disposition": "attachment;filename=chemical_forms.csv"})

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
