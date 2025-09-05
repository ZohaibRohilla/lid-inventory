from flask_sqlalchemy import SQLAlchemy
from datetime import datetime
from werkzeug.security import generate_password_hash, check_password_hash

db = SQLAlchemy()

class Equipment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100))
    checked_out_by = db.Column(db.String(100))
    checked_out_at = db.Column(db.DateTime, default=datetime.utcnow)
    is_returned = db.Column(db.Boolean, default=False)
    returned_at = db.Column(db.DateTime, nullable=True)

class ReleaseForm(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    program = db.Column(db.String(100))
    course = db.Column(db.String(100))
    title = db.Column(db.String(100))
    section = db.Column(db.String(100))
    description = db.Column(db.String(255))
    activity_no = db.Column(db.String(50))
    schedule = db.Column(db.String(100))
    group_count = db.Column(db.Integer)
    date_needed = db.Column(db.String(20))
    instructor = db.Column(db.String(100))
    instructor_signature = db.Column(db.String(100))
    qty = db.Column(db.String(50))
    equipment = db.Column(db.String(100))
    specs = db.Column(db.String(100))
    received_by = db.Column(db.String(100))
    received_date = db.Column(db.String(20))
    returned_to = db.Column(db.String(100))
    return_date = db.Column(db.String(20))
    released_to = db.Column(db.String(100))
    release_date = db.Column(db.String(20))

class LabItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    stock = db.Column(db.Integer, default=0)
    description = db.Column(db.String(255))

class ChemicalForm(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    # Header info
    program = db.Column(db.String(100))
    course_code = db.Column(db.String(100))
    title = db.Column(db.String(100))
    section = db.Column(db.String(100))
    course_description = db.Column(db.String(255))
    activity_no = db.Column(db.String(50))

    # Schedule table
    schedule = db.Column(db.String(100))
    group_count = db.Column(db.String(10))
    date_needed = db.Column(db.String(50))
    instructor = db.Column(db.String(100))
    instructor_signature = db.Column(db.String(100))

    # Chemical info
    chemical_name = db.Column(db.String(100))
    formula = db.Column(db.String(100))
    concentration = db.Column(db.String(100))
    is_concentrated = db.Column(db.String(50))
    volume_needed = db.Column(db.String(100))
    instructions = db.Column(db.String(255))
    remarks = db.Column(db.String(255))

    # LID staff section
    received_by = db.Column(db.String(100))
    received_date = db.Column(db.String(50))
    returned_to = db.Column(db.String(100))
    returned_date = db.Column(db.String(50))
    released_to = db.Column(db.String(100))
    released_date = db.Column(db.String(50))

class DamageForm(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100))
    contact_no = db.Column(db.String(50))
    subject_course = db.Column(db.String(100))
    semester = db.Column(db.String(50))
    date = db.Column(db.String(50))
    student_no = db.Column(db.String(50))
    year_program = db.Column(db.String(100))
    school_year = db.Column(db.String(50))
    qty = db.Column(db.String(20))
    material_name = db.Column(db.String(100))
    specification = db.Column(db.String(255))
    verified_by = db.Column(db.String(100))
    price = db.Column(db.String(50))
    action_taken = db.Column(db.String(255))

class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    # Auth
    username = db.Column(db.String(100), unique=True, nullable=False)
    email = db.Column(db.String(200), unique=True, nullable=False)
    faculty_number = db.Column(db.String(100), nullable=True)  # set unique=True if you want strict uniqueness
    password_hash = db.Column(db.String(200), nullable=False)

    # Roles: "admin" | "staff" | "faculty"
    role = db.Column(db.String(50), nullable=False, default="faculty")

    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def set_password(self, password: str):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)
