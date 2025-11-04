# create_users.py
from models import db, User
from app import app
from datetime import datetime

with app.app_context():
    if not User.query.filter_by(username='admin').first():
        u = User(username='admin', email='admin@example.com', role='admin')
        u.set_password('admin123')               # change this later!
        # important: initial approval fields
        u.status = 'approved'
        u.created_at = datetime.utcnow()
        db.session.add(u)
        db.session.commit()
        print("Seeded admin user (admin / admin123)")
    else:
        print("Admin already exists.")

