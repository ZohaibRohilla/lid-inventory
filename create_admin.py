# create_admin.py
from app import app, db  # imports your Flask app & db that's already configured
from models import User

ADMIN_USERNAME = "admin"
ADMIN_EMAIL = "admin@example.com"
ADMIN_FACULTY_NO = "A0001"
ADMIN_PASSWORD = "Admin123!"  # change this after first login

with app.app_context():
    # If an admin already exists, don't create another
    existing_admins = User.query.filter_by(role="admin").count()
    if existing_admins > 0:
        print("An admin already exists. No changes made.")
    else:
        u = User(
            username=ADMIN_USERNAME,
            email=ADMIN_EMAIL,
            faculty_number=ADMIN_FACULTY_NO,
            role="admin",
        )
        u.set_password(ADMIN_PASSWORD)
        db.session.add(u)
        db.session.commit()
        print(f"Created admin user '{ADMIN_USERNAME}'.")
