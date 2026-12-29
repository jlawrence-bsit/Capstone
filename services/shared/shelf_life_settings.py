"""IT asset shelf life settings (IT Asset Shelf Life: System Configuration of the Administrators, Settings of the
Procurement Officer; users/shared/shelf_life.py).

The shelf life of an IT asset (years from its acquisition year) and how many years before its end the Laboratory
Custodian is reminded are kept on the one system settings row (system_color, id = 1, with the system name). Every
page of IT Asset Management and Laboratories reads them through services.lab_custodian.it_assets.shelf_life_years and
reminder_years, so a change applies everywhere at once. Saving also brings the Laboratory Custodian's shelf life
reminders up to date (services.lab_custodian.shelf_life_reminders).
"""
from flask import current_app
from sqlalchemy import func

from database.connection import db
from database.models import ItAsset, Laboratory, SystemColor
from services.shared import audit
from services.lab_custodian import it_assets, laboratories
from services.lab_custodian import shelf_life_reminders as reminders

ACTION = "SHELF_LIFE_SETTINGS_UPDATED"


def _row():
    row = db.session.get(SystemColor, 1)
    if row is None:
        row = SystemColor(id=1)
        db.session.add(row)
    return row


def _whole(value):
    try:
        return int(str(value or "").strip())
    except ValueError:
        return None


def read_form(form):
    """(life, remind, errors) from the submitted form."""
    life, remind = _whole(form.get("shelf_life_years")), _whole(form.get("shelf_life_reminder_years"))
    errors = {}
    top = it_assets.MAX_SHELF_LIFE_YEARS
    if life is None or not 1 <= life <= top:
        errors["shelf_life_years"] = f"Enter a whole number of years from 1 to {top}."
    if remind is None or remind < 0:
        errors["shelf_life_reminder_years"] = "Enter a whole number of years, 0 or more."
    elif life is not None and "shelf_life_years" not in errors and remind >= life:
        errors["shelf_life_reminder_years"] = (
            f"The reminder must come before the shelf life ends: at most {life - 1} year{'s' if life - 1 != 1 else ''}.")
    return life, remind, errors


def _years(n):
    return f"{n} year{'s' if n != 1 else ''}"


def save(life, remind, user):
    """Save valid values. Returns False when nothing changed."""
    old_life, old_remind = it_assets.shelf_life_years(), it_assets.reminder_years()
    if (life, remind) == (old_life, old_remind):
        return False
    row = _row()
    row.shelf_life_years, row.shelf_life_reminder_years = life, remind
    row.updated_by = user.id
    changes = []
    if life != old_life:
        changes.append(f"Shelf life changed from {_years(old_life)} to {_years(life)}")
    if remind != old_remind:
        changes.append(f"Reminder changed from {_years(old_remind)} to {_years(remind)} before the end")
    audit.log_event(ACTION, category="USER" if user.is_operational else "ADMIN", remarks="; ".join(changes) or "Shelf life settings saved")
    db.session.commit()
    try:
        reminders.create_notifications()
    except Exception:  # noqa: BLE001 - the settings are saved; the reminders catch up at the next run
        db.session.rollback()
        current_app.logger.exception("Could not bring the shelf life reminders up to date")
    return True


def inventory_by_year(on=None, life=None, remind=None):
    """Each acquisition year of the IT assets in a laboratory (shelf life applies to them only) under the given (or saved) settings, newest first:
    {year, count, ends, left, left_text, status (within/reminded/ending/beyond), status_label}."""
    on = on or it_assets.today()
    life = life or it_assets.shelf_life_years()
    remind = it_assets.reminder_years() if remind is None else remind
    rows = (db.session.query(ItAsset.acquisition_year, func.count(ItAsset.asset_id))
            .filter(ItAsset.acquisition_year.isnot(None), laboratories.in_labs())
            .group_by(ItAsset.acquisition_year).order_by(ItAsset.acquisition_year.desc()).all())
    years = []
    for year, count in rows:
        left = year + life - on.year
        if year > on.year:
            status, label = "unknown", "Future year"
        elif left < 0:
            status, label = "beyond", "Beyond Shelf Life"  # its shelf life has passed
        elif left == 0:
            status, label = "ending", "Ends This Year"
        elif left <= remind:
            status, label = "reminded", "Reminder Period"
        else:
            status, label = "within", "Within Shelf Life"
        used = 0 if year > on.year else min(100, round((on.year - year) / life * 100))
        years.append({"year": year, "count": count, "ends": year + life, "left": left,
                      "left_text": reminders.left_text(left) if year <= on.year else "—",
                      "remind_from": year + life - remind, "used": used,
                      "status": status, "status_label": label})
    return years


def page_context(values=None, errors=None):
    """What the settings page shows. `values` are the submitted values when they were refused."""
    life, remind = it_assets.shelf_life_years(), it_assets.reminder_years()
    row = db.session.get(SystemColor, 1)
    years = inventory_by_year()
    by_status = {}
    for y in years:
        by_status[y["status"]] = by_status.get(y["status"], 0) + y["count"]
    upcoming = sorted((y for y in years if y["status"] == "within"), key=lambda y: y["remind_from"])
    return {
        "life": life,
        "remind": remind,
        "values": values or {"shelf_life_years": life, "shelf_life_reminder_years": remind},
        "errors": errors or {},
        "max_years": it_assets.MAX_SHELF_LIFE_YEARS,
        "defaults": (it_assets.DEFAULT_SHELF_LIFE_YEARS, it_assets.DEFAULT_REMINDER_YEARS),
        "years": years,
        "total": sum(y["count"] for y in years),
        # (key, label, count, what it means)
        "summary": [
            ("within", "Within Shelf Life", by_status.get("within", 0), f"More than {_years(remind)} left"),
            ("reminded", "Reminder Period", by_status.get("reminded", 0) + by_status.get("ending", 0),
             f"{_years(remind)} left or less; the custodian is reminded"),
            ("beyond", "Beyond Shelf Life", by_status.get("beyond", 0), "Its shelf life has passed"),
        ],
        "labs": Laboratory.query.count(),
        "no_year": ItAsset.query.filter(ItAsset.acquisition_year.is_(None), laboratories.in_labs()).count(),
        "next_reminder": upcoming[0] if upcoming else None,
        "today": it_assets.today(),
        "updated_at": getattr(row, "updated_at", None),
        "custodians": len(reminders.custodian_ids()),
    }
