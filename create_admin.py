from app import app, db
from models import User

with app.app_context():
    if not User.query.filter_by(username='admin').first():
        u = User(username='admin', email='admin@example.com', role='admin')
        u.set_password('admin12345')  # change after first login
        db.session.add(u)
        db.session.commit()
        print("Admin user created: admin / admin12345")
    else:
        print("Admin already exists.")
