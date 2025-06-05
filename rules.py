from datetime import datetime, timedelta

def check_overdue_items(items):
    alerts = []
    for item in items:
        item.is_overdue = False  # default
        if not item.is_returned and item.checked_out_at:
            if datetime.utcnow() - item.checked_out_at > timedelta(days=3):
                item.is_overdue = True
                alerts.append(f"{item.name} is overdue!")
    return alerts
