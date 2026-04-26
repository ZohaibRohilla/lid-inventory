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

    # Form fields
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

    # ---- approvals & receipt metadata ----
    status = db.Column(db.String(20), default="pending")  # 'pending' | 'approved' | 'declined'
    submitted_at = db.Column(db.DateTime, default=datetime.utcnow)
    request_ref = db.Column(db.String(40), index=True)
    ref_code = db.Column(db.String(40), unique=True, index=True)  # e.g., ERF-2025-00023

    submitted_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)  # faculty who submitted
    decided_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)    # staff who approved/declined
    decided_at = db.Column(db.DateTime, nullable=True)

    submitter = db.relationship('User', foreign_keys=[submitted_by],
                                backref='submitted_release_forms')
    decider = db.relationship('User', foreign_keys=[decided_by],
                              backref='decided_release_forms')
    decision_notes = db.Column(db.String(255), nullable=True)

class LabItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    stock = db.Column(db.Integer, default=0)
    description = db.Column(db.String(255))

    # New fields for maintenance
    maintenance_status = db.Column(db.String(100), nullable=True)   # e.g., "OK", "Needs Calibration"
    maintenance_notes = db.Column(db.String(255), nullable=True)    # free-form notes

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

    # ---- approvals & receipt metadata ----
    status = db.Column(db.String(20), default="pending")  # 'pending' | 'approved' | 'declined'
    submitted_at = db.Column(db.DateTime, default=datetime.utcnow)
    request_ref = db.Column(db.String(40), index=True)
    ref_code = db.Column(db.String(40), unique=True, index=True)  # e.g., CRF-2025-00011

    submitted_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)  # faculty who submitted
    decided_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)    # staff who approved/declined
    decided_at = db.Column(db.DateTime, nullable=True)

    submitter = db.relationship('User', foreign_keys=[submitted_by],
                                backref='submitted_chemical_forms')
    decider = db.relationship('User', foreign_keys=[decided_by],
                              backref='decided_chemical_forms')
    decision_notes = db.Column(db.String(255), nullable=True)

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

    # Identity & auth
    username = db.Column(db.String(100), unique=True, nullable=False)
    password_hash = db.Column(db.String(200), nullable=False)
    email = db.Column(db.String(200), unique=True, nullable=True)
    faculty_number = db.Column(db.String(100), nullable=True)
    first_name = db.Column(db.String(100), nullable=True)
    middle_name = db.Column(db.String(100), nullable=True)
    surname = db.Column(db.String(100), nullable=True)

    # Role
    role = db.Column(db.String(50), nullable=False, default="faculty")  # 'admin' | 'staff' | 'faculty'

    # ---- account approval workflow ----
    # New signups: status='pending'; admins decide (approved/declined)
    status = db.Column(db.String(20), nullable=False, default="pending", index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    decided_by = db.Column(db.Integer, nullable=True)     # User id of the approver (admin)
    decided_at = db.Column(db.DateTime, nullable=True)
    decision_notes = db.Column(db.String(255), nullable=True)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    @property
    def full_name(self) -> str:
        parts = [
            (self.first_name or "").strip(),
            (self.middle_name or "").strip(),
            (self.surname or "").strip(),
        ]
        return " ".join(part for part in parts if part)

    @property
    def display_name(self) -> str:
        first = (self.first_name or "").strip()
        middle = (self.middle_name or "").strip()
        surname = (self.surname or "").strip()

        if not first and not surname:
            return self.username

        parts = []
        if first:
            parts.append(first)
        if middle:
            parts.append(f"{middle[0].upper()}.")
        if surname:
            parts.append(surname)
        return " ".join(parts)

    @property
    def is_approved(self) -> bool:
        return (self.status or "").lower() == "approved"
