"""The Serviceable Life page (Laboratory Management > Serviceable Life, Laboratory Custodian).

One row an item: the Windows PCs and the Mac PCs always, then the items the Laboratory Custodian added (services.lab_custodian.serviceable_life_items), each with its
serviceable life (years from the acquisition year) and how many years before its end the Laboratory Custodian is reminded. The Windows PCs' years are
on the one system settings row (system_color, id = 1). IT Equipment Management, Laboratories and the reminders read them from
there, so a change applies everywhere at once; the route brings the reminders up to date (serviceable_life_reminders.refresh).
"""
import re
from collections import Counter

from database.connection import db
from database.models import ItAsset, ServiceableLifeItem, SystemColor
from services.shared import audit
from services.lab_custodian import cleaning_schedules, it_assets, laboratories
from services.lab_custodian import serviceable_life_items as items
from services.lab_custodian import serviceable_life_reminders as reminders

ACTION = "SERVICEABLE_LIFE_SETTINGS_UPDATED"
NAME_LONGEST = 50
_NAME = re.compile(r"[^\W_][\w .,&'()/+-]*")


def _whole(value):
    try:
        return int(str(value or "").strip())
    except ValueError:
        return None


def _years(n):
    return f"{n} year{'s' if n != 1 else ''}"


# ------------------------------------------------------------------ reading and saving
def _read_years(form, key, errors):
    life, remind = _whole(form.get(f"life_{key}")), _whole(form.get(f"remind_{key}"))
    top = it_assets.MAX_SERVICEABLE_LIFE_YEARS
    if life is None or not 1 <= life <= top:
        errors[f"life_{key}"] = f"Enter 1 to {top} years."
    if remind is None or remind < 0:
        errors[f"remind_{key}"] = "Enter 0 or more years."
    elif f"life_{key}" not in errors and remind >= life:
        errors[f"remind_{key}"] = "Must be less than the serviceable life."
    return life, remind


def read_form(form):
    """({item id: (life, remind)} of the rows sent, (name, life, remind) of the item to add or None, {field: problem})."""
    errors, rows, new = {}, {}, None
    rules = items.rules()
    for rule in rules:
        if f"life_{rule.item_id}" in form:  # a row added by someone else meanwhile is left as it is
            rows[rule.item_id] = _read_years(form, rule.item_id, errors)
    typed = it_assets.clean_text(form.get("new_item"))
    if items.ready() and (typed or form.get("add")):
        name = cleaning_schedules.named(typed)  # Desktop: Windows PC
        if not name:
            errors["new_item"] = "Enter the item."
        elif len(name) > NAME_LONGEST or not _NAME.fullmatch(name):
            errors["new_item"] = f"Use letters and numbers, at most {NAME_LONGEST} characters."
        elif any(rule.name.lower() == name.lower() for rule in rules):
            errors["new_item"] = f"{name} is already in the list."
        new = (name, *_read_years(form, "new", errors))
    return rows, new, errors


def _log(text):
    audit.log_event(ACTION, category="USER", remarks=text)


def save(rows, new, user_id):
    """Save what read_form() gave. Returns whether anything changed."""
    done = False
    for rule in items.rules():
        life, remind = rows.get(rule.item_id, (rule.life, rule.remind))
        same = (life, remind) == (rule.life, rule.remind)
        if rule.item_id == items.MAC_ID and (done or not same):  # done: the Windows PCs changed, whose years these were until now
            row = ServiceableLifeItem.query.filter_by(name=rule.name).first()
            if row is None:
                row = ServiceableLifeItem(name=rule.name)
                db.session.add(row)
            row.serviceable_life_years, row.reminder_years = life, remind
        if same:
            continue
        if rule.item_id == items.MAC_ID:
            pass
        elif rule.item_id:
            row = db.session.get(ServiceableLifeItem, rule.item_id)
            if row is None:  # removed meanwhile
                continue
            row.serviceable_life_years, row.reminder_years = life, remind
        else:
            row = db.session.get(SystemColor, 1)
            if row is None:
                row = SystemColor(id=1)
                db.session.add(row)
            row.serviceable_life_years, row.serviceable_life_reminder_years = life, remind
        row.updated_by = user_id
        changes = [f"Serviceable life changed from {_years(rule.life)} to {_years(life)}"] if life != rule.life else []
        if remind != rule.remind:
            changes.append(f"Reminder changed from {_years(rule.remind)} to {_years(remind)} before the end")
        _log((f"{rule.name}: " if rule.name != items.PC else "") + "; ".join(changes))
        done = True
    if new:
        name, life, remind = new
        db.session.add(ServiceableLifeItem(name=name, serviceable_life_years=life, reminder_years=remind, updated_by=user_id))
        _log(f"{name}: added with a serviceable life of {_years(life)} and a reminder {_years(remind)} before the end")
        done = True
    if done:
        db.session.commit()
        items.forget()
    return done


def remove(item_id):
    """Take an added item out of Serviceable Life; its assets are not touched. Returns its name, or None when it is gone already."""
    row = db.session.get(ServiceableLifeItem, item_id) if items.ready() else None
    if row is None or row.name == laboratories.MAC_PC:  # always included
        return None
    name = row.name
    db.session.delete(row)
    _log(f"{name}: removed")
    db.session.commit()
    items.forget()
    return name


# ------------------------------------------------------------------ the page
def inventory(on=None):
    """The assets that have a serviceable life, by item and acquisition year, the Windows PCs and Mac PCs first and the newest year first:
    [{ref, item, year, count, ends, left_text, status (within/reminded/ending/beyond)}]. The PCs: those in a laboratory."""
    on = on or it_assets.today()
    pcs = db.session.query(ItAsset.asset_id, ItAsset.acquisition_year).filter(ItAsset.acquisition_year.isnot(None), laboratories.pcs_in_labs())
    counts = Counter((items.MAC_ID if asset in items.macs() else items.WINDOWS_ID, year) for asset, year in pcs)
    counts.update((item_id, year) for item_id, year in items.members().values() if year)
    found = []
    for rule in items.rules():
        for year in sorted((year for item_id, year in counts if item_id == rule.item_id and year <= on.year), reverse=True):
            left = year + rule.life - on.year
            found.append({"ref": items.ref_of(rule.item_id, year), "item": rule.name, "year": year, "count": counts[rule.item_id, year],
                          "ends": year + rule.life, "left_text": reminders.left_text(left),
                          "status": "beyond" if left < 0 else "ending" if left == 0 else "reminded" if left <= rule.remind else "within"})
    return found


def suggestions():
    """The kinds of item in the inventory that are not in the list yet."""
    from services.lab_custodian import asset_imports
    A, have = ItAsset, {rule.name for rule in items.rules()}
    rows = db.session.query(A.asset_id, A.description, A.first_import_id, A.last_import_id).all()
    return sorted(set(asset_imports.types_of(rows).values()) - have - {"", "Other", items.PC})


def page_context(form=None, errors=None):
    """What the page shows. form: what was sent, when it was refused."""
    form = form or {}
    rows = [{"id": rule.item_id, "name": rule.name, "always": rule.item_id in (items.WINDOWS_ID, items.MAC_ID), "life": form.get(f"life_{rule.item_id}", rule.life), "saved_life": rule.life,
             "remind": form.get(f"remind_{rule.item_id}", rule.remind), "saved_remind": rule.remind} for rule in items.rules()]
    can_add = items.ready()
    return {
        "rows": rows, "errors": errors or {}, "can_add": can_add, "suggestions": suggestions() if can_add else [],
        "new": {"item": form.get("new_item", ""), "life": form.get("life_new", it_assets.DEFAULT_SERVICEABLE_LIFE_YEARS),
                "remind": form.get("remind_new", it_assets.DEFAULT_REMINDER_YEARS)},
        "max_years": it_assets.MAX_SERVICEABLE_LIFE_YEARS, "name_longest": NAME_LONGEST, "inventory": inventory(),
    }
