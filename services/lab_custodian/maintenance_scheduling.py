"""The Scheduling page (IT Maintenance > Scheduling, Laboratory Custodian): one row for each equipment that is maintained automatically, with
its interval in weeks or months. What a row does is in services/lab_custodian/cleaning_schedules.py.
"""
from services.lab_custodian import asset_maintenance as rules
from services.lab_custodian import cleaning_schedules, it_assets
from services.lab_custodian.serviceable_life_settings import _NAME, NAME_LONGEST


def _read_interval(length, unit, key, errors):
    """The interval as it is saved: months, or weeks as a negative number."""
    length = (length or "").strip()
    if not (length.isascii() and length.isdigit() and len(length) <= 4 and 1 <= int(length) <= rules.MAX_INTERVAL):
        errors[key] = f"Enter 1 to {rules.MAX_INTERVAL}."
        return None
    if unit == "weeks" and not rules.weeks_ready():
        errors[key] = "Weeks can be used after the database is updated."
        return None
    return int(length) * (-1 if unit == "weeks" else 1)


def _sent(form):
    """{name: (length, unit)} of the rows sent."""
    return {name: (length, unit) for name, length, unit in zip(form.getlist("name"), form.getlist("length"), form.getlist("unit"))}


def read_form(form):
    """({name: interval} of the rows sent, (name, interval) of the row to add or None, {name of the row, or "new" and "new_name": problem})."""
    errors, plan, new = {}, {name: interval for name, interval, _ in cleaning_schedules.plan()}, None
    rows = {name: _read_interval(length, unit, name, errors) for name, (length, unit) in _sent(form).items()}
    typed, length = it_assets.clean_text(form.get("new_name")), form.get("new_length", "").strip()
    same = all(rows[name] == plan.get(name) for name in rows)
    if typed or length or form.get("add") and same:  # the plus button also saves the other rows
        name = cleaning_schedules.named(typed)
        if not name:
            errors["new_name"] = "Enter the name."
        elif len(name) > NAME_LONGEST or not _NAME.fullmatch(name):
            errors["new_name"] = f"Use letters and numbers, at most {NAME_LONGEST} characters."
        elif name.lower() in {have.lower() for have in plan}:
            errors["new_name"] = f"{name} is already in the list."
        new = (name, _read_interval(length, form.get("new_unit"), "new", errors))
    return rows, new, errors


def _parts(interval):
    return str(abs(interval)), "weeks" if interval < 0 else "months"


def page_context(form=None, errors=None):
    """What the page shows. form: what was sent, when it was refused."""
    from services.lab_custodian import asset_imports
    from database.connection import db
    A, plan, sent = rules.ItAsset, cleaning_schedules.plan(), _sent(form) if form else {}
    rows = []
    for name, interval, saved in plan:
        length, unit = _parts(interval)
        now = sent.get(name, (length, unit))
        rows.append({"name": name, "length": now[0], "unit": now[1], "saved_length": length, "saved_unit": unit, "saved": saved})
    kinds = set(asset_imports.types_of(db.session.query(A.asset_id, A.description, A.first_import_id, A.last_import_id).all()).values())
    return {"rows": rows, "errors": errors or {}, "name_longest": NAME_LONGEST, "today": it_assets.today().isoformat(),
            "units": {unit: label for unit, label in rules.UNITS.items() if unit == "months" or rules.weeks_ready()},
            "suggestions": sorted((kinds | set(cleaning_schedules.DEFAULTS)) - {row["name"] for row in rows} - {"", "Other", "PC"}),
            "new": {"name": form.get("new_name", "") if form else "", "length": form.get("new_length", "") if form else "",
                    "unit": form.get("new_unit", "months") if form else "months"}}
