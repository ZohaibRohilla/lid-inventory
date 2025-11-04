# migrate_user_approval.py
from app import app, db
from sqlalchemy import text

with app.app_context():
    ddl = [
        "ALTER TABLE user ADD COLUMN status VARCHAR(20) DEFAULT 'pending'",
        "ALTER TABLE user ADD COLUMN created_at DATETIME",
        "ALTER TABLE user ADD COLUMN decided_by INTEGER",
        "ALTER TABLE user ADD COLUMN decided_at DATETIME",
        "ALTER TABLE user ADD COLUMN decision_notes VARCHAR(255)"
    ]
    for stmt in ddl:
        try:
            db.session.execute(text(stmt))
            db.session.commit()
            print(f"OK: {stmt}")
        except Exception as e:
            # Likely 'duplicate column name' if already added — safe to ignore
            db.session.rollback()
            print(f"Skip: {stmt} ({e})")

    # Backfill existing users as approved so they can still log in
    db.session.execute(text(
        "UPDATE user SET status='approved' WHERE status IS NULL OR status=''"))
    db.session.commit()
    print("Backfill done. ✅")
