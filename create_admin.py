from models import db, User
from werkzeug.security import generate_password_hash
from app import app

with app.app_context():
    # Create the tables (in case they don’t exist)
    db.create_all()

    # Create admin user
    if not User.query.filter_by(username='admin').first():
        admin = User(
            username='admin',
            password_hash=generate_password_hash('password123')
        )
        db.session.add(admin)
        db.session.commit()
        print("Admin user created.")
    else:
        print("Admin user already exists.")
