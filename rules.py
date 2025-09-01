from datetime import datetime, timedelta

# For testing: use seconds=5. When you're done testing, switch to: OVERDUE_DELTA = timedelta(days=3)
OVERDUE_DELTA = timedelta(seconds=5)

def check_overdue_items(items):
    """
    Marks items as overdue if now - checked_out_at > OVERDUE_DELTA and not returned.
    Assumes checked_out_at is stored in UTC (naive).
    """
    alerts = []
    now = datetime.utcnow()
    for item in items:
        # defensive: ensure attribute exists
        overdue = False
        if getattr(item, "is_returned", True) is False and getattr(item, "checked_out_at", None):
            try:
                if now - item.checked_out_at > OVERDUE_DELTA:
                    overdue = True
            except Exception:
                overdue = False

        # Optionally persist a flag if your model has `is_overdue`
        if hasattr(item, "is_overdue"):
            item.is_overdue = overdue

        if overdue:
            alerts.append(f"{item.name} is overdue!")
    return alerts


def check_low_stock(lab_items, threshold=3):
    """
    Returns a list of low-stock alert strings.
    """
    alerts = []
    for li in lab_items:
        if getattr(li, "stock", None) is not None and li.stock < threshold:
            alerts.append(f"{li.name} is low on stock!")
    return alerts
