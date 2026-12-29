"""Supply and Property Officer: Supply Distribution. The records of what was given out, the usage of each item by person,
and the plan of the next distribution. The rules are in services/property_manager/supply_distribution.py."""
from flask import abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user

from auth.authentication import property_officer_required
from database.connection import db
from database.models import SupplyDistribution
from services.shared import audit, sheets, transfer_history
from services.property_manager import supply_distribution as rules
from services.shared.sheets import Column

from . import property_bp
from .property_records import _no_store

NAV = "supply_distribution"
PAGE = "Supply Distribution"
_HERE = "/supply-distribution"


def _render(page, status=200, **values):
    return _no_store((render_template(f"property_manager/{page}.html", nav=NAV, rules=rules, **values), status))


def _get(record_id, lock=False):
    query = SupplyDistribution.query.filter_by(distribution_id=record_id, is_deleted=False) if rules.ready() else None
    if query is not None and lock:
        query = query.with_for_update().populate_existing()
    return (query.first() if query is not None else None) or abort(404)


def _not_ready():
    flash("Supply Distribution is not available until the database is updated.", "warning")
    return redirect(url_for("property.supply_distribution"))


@property_bp.route(_HERE)
@property_officer_required
def supply_distribution():
    filters, ready = rules.list_filters(request.args), rules.ready()
    pagination = rules.list_query(filters).paginate(
        page=request.args.get("page", 1, type=int), per_page=filters["per_page"], error_out=False) if ready else None
    partial = request.headers.get("X-Requested-With") == "fetch"
    response = _render("_distribution_results" if partial else "distributions", ready=ready, pagination=pagination, filters=filters,
                       has_filters=rules.has_filters(filters), options=rules.list_options(filters) if ready else {})
    response.headers["Vary"] = "X-Requested-With"
    return response


def _download(name, title, columns, rows, count, used):
    body = sheets.workbook(sheets.sheet_title(title, set()), columns, rows)
    audit.log_event("REPORT_EXPORTED", category="USER", remarks=f"{title} (XLSX), {count} record(s)")
    db.session.commit()
    return transfer_history.exported(sheets.download(body, name), PAGE, count, used)


@property_bp.route(f"{_HERE}/export")
@property_officer_required
def export_distributions():
    """One row for each item."""
    if not rules.ready():
        return _not_ready()
    filters = rules.list_filters(request.args)
    records = rules.list_query(filters).limit(sheets.MAX_ROWS + 1).all()
    rows = [{"date": r.distributed_on, "year": r.school_year, "semester": rules.SEMESTERS[r.semester], "served": rules.SERVED[r.served],
             "group": r.group_name, "people": r.people, "item": i.name, "unit": i.unit, "given": float(i.quantity),
             "left": float(i.left_over) or None, "lacking": float(i.lacking) or None, "remarks": r.remarks} for r in records for i in r.items]
    back = redirect(url_for("property.supply_distribution") + (f"?{request.query_string.decode('latin-1')}" if request.query_string else ""))
    if not rows or len(rows) > sheets.MAX_ROWS:
        flash(f"There are more than {sheets.MAX_ROWS:,} rows. Use the search or filters to export fewer." if rows
              else "There are no records to export.", "warning")
        return back
    columns = [Column("date", "Date Distributed", "date", width=18), Column("year", "School Year", width=14), Column("semester", "Semester", width=16),
               Column("served", "Served", width=14), Column("group", "Office or Group", width=26), Column("people", "People Served", "number", width=15),
               Column("item", "Item", "long", width=40), Column("unit", "Unit", width=12), Column("given", "Quantity Given", "money", width=16),
               Column("left", "Left Over", "money", width=12), Column("lacking", "Lacking", "money", width=12), Column("remarks", "Remarks", "long", width=34)]
    return _download("supply-distribution", PAGE, columns, rows, len(rows), lambda: transfer_history.used(filters, rules.list_options(filters)))


# ------------------------------------------------------------------ one distribution
@property_bp.route(f"{_HERE}/<int:record_id>")
@property_officer_required
def distribution_details(record_id):
    return _render("distribution", record=_get(record_id), archived=None, back_url=url_for("property.supply_distribution"))


def _form(values, record=None, problems=(), changed=False, status=200, version=None):
    return _render("distribution_form", status, values=values, record=record, problems=problems, changed=changed or bool(problems),
                   version=version or (rules.version(record) if record else ""), supplies=list(rules.supplies().values()),
                   groups=rules.group_names(), years=rules.school_years(values["school_year"]))


def _save(record_id=None):
    record = _get(record_id, lock=True) if record_id else None
    values = rules.read_form(request.form)
    if record and request.form.get("version") != rules.version(record):
        db.session.rollback()
        return _form(values, _get(record_id), ["Someone else changed this distribution while you were editing. Check the values and save again."], status=409)
    try:
        saved, problems = rules.save(record, values, current_user)
        if problems:
            db.session.rollback()
            return _form(values, _get(record_id) if record_id else None, problems, status=400)
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to save a supply distribution.")
        return _form(values, _get(record_id) if record_id else None, ["Unable to save. Nothing was changed. Please try again."], status=500)
    flash("Distribution updated." if record_id else "Distribution saved.", "success")
    return redirect(url_for("property.distribution_details", record_id=saved.distribution_id))


@property_bp.route(f"{_HERE}/new", methods=["GET", "POST"])
@property_officer_required
def new_distribution():
    if not rules.ready():
        return _not_ready()
    return _save() if request.method == "POST" else _form(rules.blank())


@property_bp.route(f"{_HERE}/<int:record_id>/edit", methods=["GET", "POST"])
@property_officer_required
def edit_distribution(record_id):
    if request.method == "POST":
        return _save(record_id)
    record = _get(record_id)
    return _form(rules.values_of(record), record)


@property_bp.route(f"{_HERE}/<int:record_id>/delete", methods=["POST"])
@property_officer_required
def delete_distribution(record_id):
    record = _get(record_id, lock=True)
    try:
        rules.delete(record, current_user)
        db.session.commit()
        flash("Distribution moved to the Archive.", "success")
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to delete supply distribution %s.", record_id)
        flash("Unable to delete the distribution. Nothing was changed.", "error")
    return redirect(url_for("property.supply_distribution"))


# ------------------------------------------------------------------ usage and the next distribution
@property_bp.route(f"{_HERE}/usage")
@property_officer_required
def supply_usage():
    return _render("distribution_usage", items=list(rules.usage(rules.history()).values()))


@property_bp.route(f"{_HERE}/usage/item")
@property_officer_required
def supply_usage_item():
    key = (request.args.get("served", ""), rules.fold(request.args.get("item", "")), rules.fold(request.args.get("unit", "")))
    return _render("distribution_usage_item", item=rules.usage(rules.history()).get(key) or abort(404))


@property_bp.route(f"{_HERE}/plan")
@property_officer_required
def plan_distribution():
    values, people, allowance, problems, asked = rules.plan_filters(request.args)
    advice = rules.plan(values["served"], values["group"], people, allowance) if asked else None
    return _render("distribution_plan", values=values, people=people, problems=problems, advice=advice, groups=rules.group_names())


@property_bp.route(f"{_HERE}/plan/use", methods=["POST"])
@property_officer_required
def use_plan():
    """The plan, with the quantities as typed: an Excel file, or the form of a new distribution filled in with it."""
    if not rules.ready():
        return _not_ready()
    form = {**rules.read_form(request.form)}
    items = [row for row in form["items"] if row and rules._amount(row["quantity"])]
    if not items:
        flash("Enter a quantity for at least one item.", "warning")
        return redirect(url_for("property.plan_distribution", served=form["served"], group=form["group_name"], people=form["people"],
                                allowance=request.form.get("allowance", rules.ALLOWANCE)))
    served = form["served"] if form["served"] in rules.SERVED else "EMPLOYEES"
    if request.form.get("action") == "export":
        stock = rules.supplies()
        rows = []
        for row in items:
            supply, quantity = stock.get(rules._key(row["name"], row["unit"])), rules._amount(row["quantity"])
            held = supply.stock if supply else None
            rows.append({"item": row["name"], "unit": row["unit"], "quantity": float(quantity), "stock": None if held is None else float(held),
                         "request": float(max(0, quantity - (held or 0)))})
        columns = [Column("item", "Item", "long", width=44), Column("unit", "Unit", width=14), Column("quantity", "Quantity to Distribute", "money", width=22),
                   Column("stock", "In Stock", "money", width=14), Column("request", "To Request", "money", width=14)]
        return _download("supply-distribution-plan", "Supply Distribution Plan", columns, rows, len(rows),
                         [("Served", rules.whom(served, form["group_name"])), ("People", form["people"])])
    return _form({**rules.blank(), "served": served, "group_name": form["group_name"], "people": form["people"], "items": items}, changed=True)
