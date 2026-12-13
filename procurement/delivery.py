"""Delivery Monitoring: property and supply items in Bidding and On Delivery.

The Procurement Officer adds, edits and removes items here; the Supply and Property Officer sees them read-only
(property_office/routes.py)."""

from flask import abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import func

from auth.authentication import procurement_officer_required
from database.connection import db
from database.models import DeliveryItem
from services import audit
from services import delivery as rules

from . import procurement_bp


def _context(**extra):
    return dict(
        nav="delivery_monitoring", grouped=rules.items_by_stage(), stages=rules.STAGES, statuses=rules.STATUSES,
        item_types=rules.ITEM_TYPES, type_groups=rules.ITEM_TYPE_GROUPS, tones=rules.STATUS_TONES,
        status_label=rules.status_label, **extra,
    )


@procurement_bp.route("/delivery-monitoring")
@procurement_officer_required
def delivery_monitoring():
    return render_template("procurement_officer/delivery_monitoring.html", **_context(can_edit=True))


def _render_form(values, item=None, status_code=200):
    return render_template(
        "procurement_officer/delivery_item_form.html", nav="delivery_monitoring", values=values, item=item,
        stages=rules.STAGES, statuses=rules.STATUSES, item_types=rules.ITEM_TYPES, units=rules.UNITS,
        other_unit=rules.OTHER_UNIT,
    ), status_code


def _save(item, cleaned, action):
    is_new = item is None
    if is_new:
        item = DeliveryItem(created_by=current_user.id)
        db.session.add(item)
    moved = not is_new and item.stage != cleaned["stage"]
    for key, value in cleaned.items():
        setattr(item, key, value)
    item.updated_by = current_user.id
    item.updated_at = func.now()
    db.session.flush()
    audit.log_event(
        action, category="USER",
        remarks=f"{rules.ITEM_TYPES[item.item_type]} \"{item.item_name}\": {item.quantity:,} {item.unit or ''}, "
                f"{rules.STAGES[item.stage]} / {rules.status_label(item)}",
    )
    db.session.commit()
    if is_new:
        flash(f"“{item.item_name}” added to {rules.STAGES[item.stage]}.", "success")
    elif moved:
        flash(f"“{item.item_name}” moved to {rules.STAGES[item.stage]}.", "success")
    else:
        flash(f"“{item.item_name}” updated.", "success")


@procurement_bp.route("/delivery-monitoring/items/new", methods=["GET", "POST"])
@procurement_officer_required
def create_delivery_item():
    if request.method == "GET":
        stage = rules.STAGE_SLUGS.get(request.args.get("stage", ""), "BIDDING")
        return _render_form(rules.blank_values(stage))

    values, cleaned, errors = rules.parse_form(request.form)
    if errors:
        for error in errors:
            flash(error, "error")
        return _render_form(values, status_code=400)
    try:
        _save(None, cleaned, "PROCUREMENT_DELIVERY_ITEM_CREATED")
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to add a delivery item.")
        flash("Unable to add the item. Nothing was saved. Please try again.", "error")
        return _render_form(values, status_code=500)
    return redirect(url_for("procurement.delivery_monitoring"))


@procurement_bp.route("/delivery-monitoring/items/<int:item_id>/edit", methods=["GET", "POST"])
@procurement_officer_required
def edit_delivery_item(item_id):
    item = db.session.get(DeliveryItem, item_id) or abort(404)
    if request.method == "GET":
        return _render_form(rules.values_from_item(item), item)

    values, cleaned, errors = rules.parse_form(request.form)
    if errors:
        for error in errors:
            flash(error, "error")
        return _render_form(values, item, 400)
    try:
        _save(item, cleaned, "PROCUREMENT_DELIVERY_ITEM_UPDATED")
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to update delivery item %s.", item_id)
        flash("Unable to save the changes. Nothing was changed. Please try again.", "error")
        return _render_form(values, item, 500)
    return redirect(url_for("procurement.delivery_monitoring"))


@procurement_bp.route("/delivery-monitoring/items/<int:item_id>/delete", methods=["POST"])
@procurement_officer_required
def delete_delivery_item(item_id):
    item = db.session.get(DeliveryItem, item_id) or abort(404)
    name = item.item_name
    try:
        audit.log_event(
            "PROCUREMENT_DELIVERY_ITEM_REMOVED", category="USER",
            remarks=f"{rules.ITEM_TYPES.get(item.item_type, item.item_type)} \"{name}\" "
                    f"({rules.STAGES.get(item.stage, item.stage)})",
        )
        db.session.delete(item)
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to remove delivery item %s.", item_id)
        flash("Unable to remove the item. Nothing was changed. Please try again.", "error")
    else:
        flash(f"“{name}” removed.", "success")
    return redirect(url_for("procurement.delivery_monitoring"))
