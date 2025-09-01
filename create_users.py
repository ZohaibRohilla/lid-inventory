from app import db, User, app

with app.app_context():
    # Create LID Head
    lid_head = User(username="admin", role="lid_head")
    lid_head.set_password("password123")  # change password if you want
    db.session.add(lid_head)

    # Create Lab Staff
    lab_staff = User(username="staff", role="lab_staff")
    lab_staff.set_password("staff123")  # change password if you want
    db.session.add(lab_staff)

    db.session.commit()

print("staff123LID Head and Lab Staff accounts created successfully.")
