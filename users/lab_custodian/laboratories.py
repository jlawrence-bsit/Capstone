"""Laboratory Custodian: Laboratories.

The list of computer laboratories (live search, sort and pages), one laboratory with its stations, adding and
deleting a laboratory, removing stations, and one station: its name and the IT assets at it
(System Unit, Monitor, Keyboard, Mouse, UPS). A station's condition follows its items (services.lab_custodian.laboratories).
The list and one laboratory can be exported to Excel (one sheet per laboratory, one row per station). Nothing is imported here: PCs come
from IT Equipment Management, and go in a laboratory there or in Add Laboratory.
The rules live in services/lab_custodian/laboratories.py.
"""
import re
from collections import Counter

from flask import abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from database.connection import db
from database.models import ItAsset, Laboratory, LabStation
from services.shared import audit, deleted_records, listing, notification_view, sheets, transfer_history
from services.lab_custodian import asset_imports, cleaning_schedules, condition_reminders, equipment_disposal, equipment_transfers, laboratory_items, pc_distribution, serviceable_life_reminders
from services.lab_custodian import component_transfers
from services.lab_custodian import pc_components as component_list
from services.lab_custodian import serviceable_life_items as life_items
from services.lab_custodian import serviceable_life_settings as life_rules
from services.lab_custodian import it_assets as asset_rules
from services.lab_custodian import laboratories as rules
from services.shared.sheets import Column

from users.shared.records_blueprint import records_bp
from .it_assets import _get_asset, _no_store, _origin, lab_custodian_required


def _get_lab(lab_id, lock=False, full=False):
    """The laboratory, or 404. `full` loads its stations and their equipment at once (two queries, not one a station)."""
    query = db.session.query(Laboratory).filter_by(lab_id=lab_id)
    if full:
        query = query.options(selectinload(Laboratory.stations).selectinload(LabStation.assets))
    lab = (query.with_for_update().populate_existing() if lock else query).first()
    if lab is None:
        abort(404)
    return lab


def _get_station(station_id, lock=False):
    query = db.session.query(LabStation).filter_by(station_id=station_id)
    station = (query.with_for_update().populate_existing() if lock else query).first()
    if station is None:
        abort(404)
    return station


def _conditions(stations):
    """{station id: the condition of its PC}."""
    return {s.station_id: unit.condition or "" for s in stations if (unit := rules.slots_of(s).get("system_unit"))}


def _saved(what):
    """Commit, or roll back and say so. Returns True when saved."""
    try:
        db.session.commit()
        serviceable_life_reminders.refresh(current_user)
        return True
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to save %s.", what)
        flash("Unable to save the changes. Nothing was changed. Please try again.", "error")
        return False




@records_bp.app_context_processor
def _sidebar_counts():
    # A function, not a number: only the Laboratory Custodian's sidebar asks for it.
    return {"serviceable_life_attention": serviceable_life_reminders.attention}


# ------------------------------------------------------------------ the list

@records_bp.route("/laboratories")
@lab_custodian_required
def laboratories():
    filters = rules.list_filters(request.args)
    pagination = listing.page_of(rules.labs_query(filters))
    partial = request.headers.get("X-Requested-With") == "fetch"
    response = _no_store(render_template(
        "lab_custodian/_laboratory_results.html" if partial else "lab_custodian/laboratories.html",
        nav="laboratories", pagination=pagination, filters=filters,
        due=serviceable_life_reminders.due_in_labs(asset_rules.today()), issues=condition_reminders.pcs_with_issues(),
        others={lab_id: len(numbers) for lab_id, numbers in laboratory_items.numbers().items()},
        components_ready=component_list.ready(), has_filters=any(filters[k] for k in ("q", "state")), options=rules.filter_options(filters)))
    response.headers["Vary"] = "X-Requested-With"
    return response


@records_bp.route("/laboratories/components", methods=["GET", "POST"])
@lab_custodian_required
def component_settings():
    """The components every PC has: the last row of a group adds one."""
    if not component_list.ready():
        return redirect(url_for("records.laboratories"))
    context = {}
    if request.method == "POST":
        group, typed = request.form.get("group", ""), request.form.get("name", "")
        try:
            name, where = component_list.add(group, typed, current_user)
            if _saved("the list of components"):
                flash(f"{name} added to {where}.", "success")
            return redirect(url_for("records.component_settings"))
        except IntegrityError:  # the same one was added at the same moment
            problem = "This component is already in the list."
        except component_list.ComponentError as error:
            problem = str(error)
        db.session.rollback()
        rules.forget_records()
        context = {"errors": {group: problem}, "typed": {group: typed[:component_list.NAME_LONGEST]}}
    return _no_store((render_template("lab_custodian/component_settings.html", nav="laboratories", **component_list.page_context(**context)), 400 if context else 200))


@records_bp.route("/laboratories/components/delete", methods=["POST"])
@lab_custodian_required
def delete_component():
    if component_list.ready():
        try:
            name = component_list.remove(request.form.get("component", ""), current_user)
            if not name:
                flash("This component is no longer in the list.", "info")
            elif _saved("the list of components"):
                flash(f"{name} deleted.", "success")
        except IntegrityError:
            db.session.rollback()
            flash("This component was just changed by someone else.", "info")
        except component_list.ComponentError as error:
            db.session.rollback()
            flash(str(error), "error")
    return redirect(url_for("records.component_settings"))


@records_bp.route("/laboratories/serviceable-life", methods=["GET", "POST"])
@lab_custodian_required
def serviceable_life_settings():
    """The items that have a serviceable life, each with its years: typed over in the table, the last row adds one."""
    page = "lab_custodian/serviceable_life.html"
    if request.method == "POST":
        rows, new, errors = life_rules.read_form(request.form)
        if errors:
            flash("Please correct the highlighted fields.", "error")
            return _no_store(render_template(page, nav="laboratories", **life_rules.page_context(request.form, errors))), 400
        try:
            changed = life_rules.save(rows, new, current_user.id)
        except IntegrityError:  # the same item was added at the same moment
            db.session.rollback()
            flash("That item is already in the list.", "error")
            return redirect(url_for("records.serviceable_life_settings"))
        if changed:
            serviceable_life_reminders.refresh(current_user)
        flash(f"{new[0]} added." if new else "Serviceable life saved." if changed else "No changes to save.", "success" if changed else "info")
        return redirect(url_for("records.serviceable_life_settings"))
    return _no_store(render_template(page, nav="laboratories", **life_rules.page_context()))


@records_bp.route("/laboratories/serviceable-life/items/<int:item_id>/delete", methods=["POST"])
@lab_custodian_required
def delete_serviceable_life_item(item_id):
    name = life_rules.remove(item_id)
    if name:
        serviceable_life_reminders.refresh(current_user)
    flash(f"{name} deleted." if name else "That item is no longer in the list.", "success" if name else "info")
    return redirect(url_for("records.serviceable_life_settings"))


@records_bp.route("/laboratories/serviceable-life/<int:year>")
@lab_custodian_required
def serviceable_life_items(year):
    """What a serviceable life reminder is about (life_items.split): the PCs of one acquisition year that are in a laboratory, and
    where, or the assets of an added item and acquisition year."""
    ref, (rule, year) = year, life_items.split(year)
    if rule is None or not 1900 <= year <= 2100:
        abort(404)
    items = ItAsset.query.filter(life_items.condition(ref)).order_by(func.lower(ItAsset.property_number)).all()
    on = asset_rules.today()
    left = serviceable_life_reminders.years_left(ref, on)
    return _no_store(render_template(
        "lab_custodian/serviceable_life_items.html", nav="laboratories", year=year, items=items, left=left, item=None if life_items.is_pcs(ref) else rule.name, pcs=rule.name + "s",
        left_text=serviceable_life_reminders.left_text(ref, on), life=rule.life, due=serviceable_life_reminders.is_due(ref, on),
        condemnable=equipment_disposal.reasons(items) if life_items.is_pcs(ref) else {}, ref=ref,
        places=rules.places([a.property_number for a in items]) if items and life_items.is_pcs(ref) else {}))


@records_bp.route("/laboratories/attention")
@lab_custodian_required
def equipment_attention():
    """What the notification of the equipment that needs attention is about (condition_reminders): each item or PC, where it is, and why."""
    found = []
    for asset, lab, station, issues in condition_reminders.entries():
        pc = station is not None and (asset is None or rules.slots_of(station).get("system_unit") is asset)
        overall = rules.pc_status(station) if pc else None
        found.append({"asset": asset, "pc": station.name if pc else "", "place": lab.name if lab else asset.location if asset else "", "issues": issues, "status": overall,
                      "state": rules.PC_STATUS_STATE.get(overall, 0), "url": url_for("records.view_lab_station", station_id=station.station_id) if pc
                      else url_for("records.it_asset_details", asset_id=asset.asset_id)})
    return _no_store(render_template("lab_custodian/equipment_attention.html", nav="laboratories", found=found, item_state=rules.item_state,
                                     back_url=notification_view.notice_back() or url_for("records.laboratories")))


def _stations_context(lab):
    """What the stations table of a laboratory needs (templates/lab_custodian/_lab_stations.html)."""
    # Serial numbers (its file's "Property Number") matched with the IT Asset records: their Property Numbers.
    serials = rules.serial_columns(lab)
    matched = rules.match_serials(rules.detail_of(s, key) for s in lab.stations for key in serials) if serials else {}
    found = rules.assets_by_number(set(matched.values()))
    numbers = {s.station_id: matched.get(rules.plain_serial(rules.detail_of(s, key))) for s in lab.stations for key in serials}
    parts = rules.components_in(lab)
    return dict(
        # The IT asset that is each PC: its system unit, or the one its file's serial number names.
        units={s.station_id: rules.slots_of(s).get("system_unit") or found.get(numbers.get(s.station_id)) for s in lab.stations},
        record_assets=rules.record_assets(lab, matched, {number: asset.asset_id for number, asset in found.items()}),
        components=parts, pc_states=rules.PC_STATUS_STATE, item_state=rules.item_state,
        pc_statuses={s.station_id: rules.pc_status(s, parts) for s in lab.stations} if parts else {},
        # The unit itself is in the Condition column.
        part_issues={s.station_id: rules.part_issues(s, [part for part in parts if part[0] != "system_unit"]) for s in lab.stations} if parts else {},
        # Stations with an item of the wrong kind in a slot (put there before only computer equipment was allowed).
        wrong=[s.name for s in lab.stations if any(not rules.fits(a, k) for k, a in rules.slots_of(s).items())],
    )


def _add_form(name="", chosen=(), problems=(), status=200):
    return _no_store((render_template(
        "lab_custodian/laboratory_add.html", nav="laboratories", values={"name": name}, chosen=set(chosen),
        problems=problems, pcs=pc_distribution.unassigned(), most=pc_distribution.CAPACITY,
        back_url=url_for("records.it_assets" if request.args.get("waiting") else "records.laboratories"),
        back_label="IT Equipment Management" if request.args.get("waiting") else "Laboratories"), status))


@records_bp.route("/laboratories/new", methods=["GET", "POST"])
@lab_custodian_required
@cleaning_schedules.follows_laboratories
def add_laboratory():
    """A new laboratory: its name, and the PCs and Macs chosen for it among those in no laboratory.
    ?waiting=1, from IT Equipment Management: the PCs that wait are chosen already, with the next name; both can be changed."""
    if request.method == "GET" and request.args.get("waiting"):
        waiting = pc_distribution.waiting()
        ids = [pc.asset.asset_id for pc in pc_distribution.unassigned() if pc.asset.asset_id in waiting and not pc.mac]
        return _add_form(pc_distribution.new_lab_names([name for (name,) in db.session.query(Laboratory.name)], 1)[0] if ids else "", ids[:pc_distribution.CAPACITY])
    if request.method == "GET":
        return _add_form(chosen=request.args.getlist("pc", type=int))  # ?pc=: the PC that no laboratory has room for
    values = rules.lab_values(request.form)
    chosen = {int(value) for value in request.form.getlist("asset") if value.isdecimal() and len(value) < 10}
    problems = rules.lab_problems(values)
    if len(chosen) > pc_distribution.CAPACITY:
        problems.append(f"A laboratory can have at most {pc_distribution.CAPACITY} PCs.")
    if problems:
        return _add_form(values["name"], chosen, problems, 400)
    try:
        lab = pc_distribution.create(values["name"], chosen, current_user)
        if lab is None:
            db.session.rollback()
            return _add_form(values["name"], chosen, ["Some of the selected PCs are no longer unassigned. Check the list and save again."], 409)
        lab_id = lab.lab_id
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return _add_form(values["name"], chosen, [f"There is already a laboratory named “{values['name']}”."], 409)
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to add a laboratory.")
        return _add_form(values["name"], chosen, ["Unable to save the laboratory. Nothing was saved. Please try again."], 500)
    serviceable_life_reminders.refresh(current_user)
    flash(f"{values['name']} added" + (f" with {len(chosen)} PC{'s' if len(chosen) != 1 else ''}." if chosen else "."), "success")
    return redirect(url_for("records.laboratory", lab_id=lab_id))


@records_bp.route("/laboratories/<int:lab_id>/edit")
@lab_custodian_required
def edit_laboratory(lab_id):
    """A laboratory has no Edit page: its old address opens the laboratory."""
    return redirect(url_for("records.laboratory", lab_id=lab_id))


@records_bp.route("/laboratories/<int:lab_id>/delete", methods=["POST"])
@lab_custodian_required
@cleaning_schedules.follows_laboratories
def delete_laboratory(lab_id):
    lab = _get_lab(lab_id, lock=True)
    kept = deleted_records.keep_laboratory(lab, current_user)  # whole, with the items at its PCs
    # Its equipment is taken off the stations first (each one logged); the items stay in IT Equipment Management.
    freed = _free_equipment([s.station_id for s in lab.stations], "laboratory")
    name, count = lab.name, len(lab.stations)
    audit.log_event(rules.LAB_DELETED, category="USER",
                    remarks=f"Laboratory {name} deleted with {count} station{'s' if count != 1 else ''}")
    db.session.delete(lab)
    if not _saved(f"the deletion of laboratory {lab_id}"):
        return redirect(url_for("records.laboratory", lab_id=lab_id))
    flash(f"{name} {'moved to the Archive' if kept else 'deleted'}." + (f" {freed} item{'s were' if freed != 1 else ' was'} taken off its PCs." if freed else ""),
          "success")
    return redirect(url_for("records.laboratories"))


def _free_equipment(station_ids, what):
    """Take every asset off these stations (locked, each one logged) before they are deleted. Returns how many."""
    if not station_ids:
        return 0
    found = (db.session.query(ItAsset).filter(ItAsset.station_id.in_(station_ids))
             .with_for_update().populate_existing().all())
    for asset in found:
        rules.take_asset(asset, current_user, note=f"; {what} deleted")
    db.session.flush()
    return len(found)


# ------------------------------------------------------------------ one laboratory and its stations
@records_bp.route("/laboratories/<int:lab_id>")
@lab_custodian_required
def laboratory(lab_id):
    lab = _get_lab(lab_id, full=True)
    return _no_store(render_template("lab_custodian/laboratory.html", nav="laboratories", lab=lab, pcs=rules.pc_count(lab), transferable=equipment_transfers.transferable(lab),
                                     others=laboratory_items.items_in(lab), can_transfer=equipment_transfers.ready(),
                                     **_stations_context(lab)))


@records_bp.route("/laboratories/stations/<int:station_id>/delete", methods=["POST"])
@lab_custodian_required
@cleaning_schedules.follows_laboratories
def delete_lab_station(station_id):
    station = _get_station(station_id, lock=True)
    lab_id, lab, name = station.lab_id, station.lab, station.name
    freed = _free_equipment([station.station_id], "station")  # its items are taken off it
    audit.log_event(rules.STATION_REMOVED, category="USER", remarks=rules.lab_remark(lab, f"station {name} removed"))
    db.session.delete(station)
    rules.touch(lab, current_user)
    if _saved(f"the removal of station {station_id}"):
        flash(f"{name} deleted from {lab.name}."
              + (f" {freed} item{'s were' if freed != 1 else ' was'} taken off it." if freed else ""), "success")
    return redirect(url_for("records.laboratory", lab_id=lab_id))


# ------------------------------------------------------------------ one item, from its page
@records_bp.route("/it-assets/<int:asset_id>/assign", methods=["GET", "POST"])
@lab_custodian_required
@cleaning_schedules.follows_laboratories
def assign_to_laboratory(asset_id):
    """Assign an item (a PC, an air conditioner, a printer, ...) to a laboratory, from its page."""
    asset, origin, back = _get_asset(asset_id), _origin(), request.values.get("back", "")
    kept = {**(origin[0] if origin else {}), **({"back": back} if back else {})}
    page = "records.maintenance_item" if kept.get("origin") == "maintenance" else "records.it_asset_details"
    item_url = url_for(page, asset_id=asset_id, **{key: value for key, value in kept.items() if key != "origin"})
    if equipment_disposal.of(asset) or not laboratory_items.can_assign(asset, rules.station_record(asset)):
        return redirect(item_url)
    problem, status, chosen = None, 200, request.form.get("lab_id", type=int)
    if request.method == "POST":
        if not chosen:
            problem, status = "Choose the laboratory.", 400
        else:
            try:
                _, lab, station = laboratory_items.assign(asset_id, chosen, current_user)
                name = f"{rules.pc_name(station.name)} of {lab.name}" if station else lab.name
                db.session.commit()
            except (laboratory_items.AssignError, IntegrityError) as error:  # the second: assigned at the same moment
                db.session.rollback()
                problem, status = str(error) if isinstance(error, laboratory_items.AssignError) else "This item was just assigned by someone else.", 409
            except Exception:  # noqa: BLE001
                db.session.rollback()
                current_app.logger.exception("Unable to assign item %s to a laboratory.", asset_id)
                problem, status = "Unable to save the assignment. Nothing was changed. Please try again.", 500
            else:
                if station:
                    serviceable_life_reminders.refresh(current_user)  # as for all the PCs assigned together (assign_laboratories)
                flash(f"Assigned to {name}.", "success")
                return redirect(item_url)
    in_maintenance = kept.get("origin") == "maintenance"
    return _no_store((render_template(
        "lab_custodian/laboratory_assign.html", nav="maintenance" if in_maintenance else "laboratories" if origin else "it_assets",
        panel="IT Maintenance" if in_maintenance else "Laboratory Management" if origin else "IT Equipment Management",
        asset=asset, labs=laboratory_items.choices(asset), chosen=chosen, problems=[problem] if problem else [], kept=kept, back_url=item_url), status))


@records_bp.route("/laboratories/<int:lab_id>/components", methods=["GET", "POST"])
@lab_custodian_required
def pc_components(lab_id):
    """The status of the components of the PCs ticked in a laboratory (?pc=): one form, saved for all of them. A component left at
    No Change stays as it is at each PC."""
    lab, saving = _get_lab(lab_id, full=True), request.method == "POST"
    picked_ids = {int(i) for i in request.values.getlist("pc") if i.isascii() and i.isdigit() and len(i) < 18}
    if saving and picked_ids:  # locked in one order, so that two people saving at once do not wait for each other
        (db.session.query(LabStation).filter(LabStation.lab_id == lab_id, LabStation.station_id.in_(picked_ids))
         .order_by(LabStation.station_id).with_for_update().populate_existing().all())
    parts = rules.components_of(lab)
    stations = [s for s in lab.stations if s.station_id in picked_ids and not rules.vacant(s) and not rules.whole_set(s)]
    components = rules.open_components(stations, parts)
    back_url = url_for("records.laboratory", lab_id=lab_id)
    if not components or (saving and len(stations) != len(picked_ids)):
        db.session.rollback()
        flash("Some of the selected PCs are no longer in this laboratory. Select them again." if saving else "Select at least one PC.", "info")
        return redirect(back_url)
    statuses, issues, problems, status = {}, {}, [], 200
    if saving:
        statuses = {key: value for key, _ in components if (value := request.form.get(f"status_{key}", "").strip())}
        issues = rules.status_issues(request.form, statuses)
        problems = rules.status_problems(statuses, stations, issues)
        if not statuses:
            problems.append("Choose the status of at least one component.")
        status = 400
        if not problems:
            before = _conditions(stations)
            changed, now = len(rules.apply_statuses_to(stations, statuses, current_user, issues)), _conditions(stations)
            told = Counter(now[pc] for pc in now if now[pc] != before[pc])
            if _saved(f"the components of PCs of laboratory {lab_id}"):
                flash(" ".join([f"{changed} PC{'s' if changed != 1 else ''} updated."] + [
                    f"Condition of {count} PC{'s' if count != 1 else ''} is now {condition or 'blank'}." for condition, count in told.items()]) if changed else "No changes to save.", "success" if changed else "info")
            return redirect(back_url)
    return _no_store((render_template(
        "lab_custodian/pc_components.html", nav="laboratories", lab=lab, stations=stations, problems=problems, chosen=statuses, issues=issues, back_url=back_url,
        units={s.station_id: rules.slots_of(s).get("system_unit") for s in stations}, pc_states=rules.PC_STATUS_STATE, item_state=rules.item_state,
        pc_statuses={s.station_id: rules.pc_status(s, parts) for s in stations}, tidy_heading=rules.tidy_heading,
        groups=rules.part_groups([{"key": key, "label": label, "choices": rules.status_choices(key, stations)} for key, label in components])), status))


# ------------------------------------------------------------------ one station
def _part_transfers(station):
    """{component: the address of its Transfer form} of those at a PC: an item with its own property number, or a component."""
    if not equipment_transfers.ready():
        return {}
    lab, items = equipment_transfers.items_at([station.station_id])
    offer = component_transfers.offer(items, lab) if items else None
    form = lambda **more: url_for("records.transfer_equipment", opened="station", **more)
    found = {key: form(asset=asset.asset_id) for key, asset in rules.slots_of(station).items() if any(item.asset is asset for item in items)}
    found.update({part["key"]: form(pc=station.station_id, only=part["key"]) for part in (offer.parts if offer else ())})
    if offer:
        found["system_unit"] = form(pc=station.station_id, only="system_unit")
    return found


def _station_page(station, values=None, problems=(), status=200, editing=True):
    """One station, on its View or Edit page."""
    unsaved, unit = values is not None, rules.slots_of(station).get("system_unit")
    current = rules.slots_of(station)
    columns = rules.shown_columns(station.lab)
    text = rules.text_columns(station.lab)
    matched = rules.match_serials(rules.detail_of(station, key) for key in rules.serial_columns(station.lab))
    found = rules.assets_by_number(matched.values())
    values = values or {"name": station.name,
                        **{key: rules.detail_of(station, key) if key in text
                           else current[key].property_number if key in current else "" for key, _ in columns}}
    components = rules.components_of(station.lab)
    overall = rules.pc_status(station, components)
    acquired = asset_imports.acquired_on(unit) if unit else None
    return _no_store((render_template(
        "lab_custodian/lab_station.html", nav="laboratories", station=station, lab=station.lab, slots=columns,
        text_keys=text, locked=rules.locked_columns(station.lab), detail_of=rules.detail_of,
        serial_keys=rules.serial_columns(station.lab), shown_heading=rules.shown_heading, tidy_heading=rules.tidy_heading, matched=matched,
        asset_ids={number: asset.asset_id for number, asset in found.items()},
        lives={number: asset_rules.serviceable_life(asset) for number, asset in found.items()},
        plain_serial=rules.plain_serial, unmatched=rules.UNMATCHED, value_longest=rules.VALUE_LONGEST,
        origin={"station": station.station_id},
        unit=unit, whole_set=rules.whole_set(station), unit_acquired=acquired, unit_life=asset_rules.serviceable_life(unit) if unit else None,
        values=values,
        current=current, problems=problems, unsaved=unsaved, version=rules.version(station),
        can_maintain=unit is not None and not equipment_disposal.of(unit),
        can_transfer=equipment_transfers.can_transfer(station), part_transfers=_part_transfers(station),
        groups=rules.part_groups(rules.parts_of(station)), issue_known=rules.issue_known, pc_status=overall, pc_state=rules.PC_STATUS_STATE.get(overall, 0),
        editing=editing, from_list=request.values.get("opened") == "list",
        fits=rules.fits, wrong=[label for key, label in columns if key in current and not rules.fits(current[key], key)],
    ), status))


@records_bp.route("/laboratories/stations/<int:station_id>/view")
@lab_custodian_required
def view_lab_station(station_id):
    return _station_page(_get_station(station_id), editing=False)


@records_bp.route("/laboratories/stations/<int:station_id>", methods=["GET", "POST"])
@lab_custodian_required
@cleaning_schedules.follows_laboratories
def lab_station(station_id):
    station = _get_station(station_id)
    if request.method == "GET":
        return _station_page(station)
    values = rules.station_values(request.form, rules.shown_columns(station.lab))
    # The PC Number and the Property Number are those of its file, and the items at it are changed by a transfer: they stay as they are.
    current = rules.slots_of(station)
    values["name"] = station.name
    for key in rules.locked_columns(station.lab) | {key for key, _ in rules.item_columns(station.lab)}:
        values[key] = current[key].property_number if key in current else rules.detail_of(station, key)
    problems, chosen = rules.station_problems(values, station)
    statuses = rules.status_values(request.form, station)
    issues = rules.status_issues(request.form, statuses)
    values.update({f"status_{key}": status for key, status in statuses.items()} | {f"issue_{key}": issue for key, issue in issues.items()})
    problems += rules.status_problems(statuses, [station], issues)
    if problems:
        return _station_page(station, values, problems, 400)
    station = _get_station(station_id, lock=True)
    if request.form.get("version") != rules.version(station):
        db.session.rollback()
        flash("This PC was changed by someone else while you were editing. Check the values and save again.", "warning")
        return _station_page(_get_station(station_id), values, (), 409)
    try:
        before = _conditions([station])
        changes = rules.apply_station(station, values, chosen, current_user) + rules.apply_statuses(station, statuses, current_user, issues=issues)
        now = _conditions([station])
        db.session.commit()
        serviceable_life_reminders.refresh(current_user)
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to update station %s.", station_id)
        flash("Unable to save the changes. Nothing was changed. Please try again.", "error")
        return _station_page(_get_station(station_id), values, (), 500)
    told = f" Condition is now {now.get(station_id) or 'blank'}." if now != before else ""
    flash(f"{rules.pc_name(station.name)} updated.{told}" if changes else "No changes to save.", "success" if changes else "info")
    return redirect(url_for("records.view_lab_station", station_id=station.station_id))


# ------------------------------------------------------------------ export
def _sheet_columns(headings):
    """A laboratory's sheet: its stations table's columns (services/lab_custodian/laboratories.py export_labs)."""
    wide = lambda key: 26 if key.startswith(("pn:", "life:")) else (12 if key == "station" else 20)
    return [Column(key, label, width=wide(key)) for key, label in headings]


def _lab_sheet(lab, headings, rows):
    """A laboratory's sheet: its name on top, and its room when it has one ("Room 202" as it is; "202" as "Room: 202"), then its table."""
    room = lab.room if (lab.room or "").lower().startswith("room") else f"Room: {lab.room}"
    return lab.name, _sheet_columns(headings), rows, [lab.name, *([room] if lab.room else [])]


@records_bp.route("/laboratories/export")
@lab_custodian_required
def export_laboratories():
    # One Excel file, one sheet per laboratory (named after it), each with its stations table's columns and rows.
    filters = rules.list_filters(request.args)
    labs = rules.export_labs(filters)
    count = sum(len(rows) for _lab, _headings, rows in labs)
    if count > sheets.MAX_ROWS:
        flash(f"There are more than {sheets.MAX_ROWS:,} rows. Use the search or filters to export fewer laboratories.", "warning")
        return redirect(url_for("records.laboratories"))
    body = sheets.workbook_of([_lab_sheet(lab, headings, rows) for lab, headings, rows in labs]
                              or [("Laboratories", [], [])])
    audit.log_event("REPORT_EXPORTED", category="USER",
                    remarks=f"laboratory PCs (XLSX), {len(labs)} laborator{'ies' if len(labs) != 1 else 'y'}, "
                            f"{count} record(s)")
    db.session.commit()
    return transfer_history.exported(sheets.download(body, "laboratories"), "Laboratory Management", count,
                                     lambda: transfer_history.used(filters, rules.filter_options(filters)))


@records_bp.route("/laboratories/<int:lab_id>/export")
@lab_custodian_required
def export_laboratory(lab_id):
    """One laboratory as an Excel file: its sheet, as in the export of the list."""
    lab = _get_lab(lab_id, full=True)
    headings, rows = rules.export_lab(lab)
    body = sheets.workbook_of([_lab_sheet(lab, headings, rows)])
    audit.log_event("REPORT_EXPORTED", category="USER",
                    remarks=f"laboratory PCs (XLSX), {lab.name}, {len(rows)} record(s)")
    db.session.commit()
    return transfer_history.exported(
        sheets.download(body, re.sub(r"[^a-z0-9]+", "-", lab.name.lower()).strip("-") or "laboratory"),
        "Laboratory Management", len(rows), [("Laboratory", lab.name)])
