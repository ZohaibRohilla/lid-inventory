from flask_sqlalchemy import SQLAlchemy
from datetime import datetime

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
