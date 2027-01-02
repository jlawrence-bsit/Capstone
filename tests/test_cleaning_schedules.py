"""PCs are cleaned every week, printers every three months and air conditioners every six months, from their acquisition date on, as soon as they are imported
(services/lab_custodian/cleaning_schedules.py). The page tests leave nothing in the database (see test_asset_imports.world)."""
import re
from datetime import date, timedelta

import pytest

from clients import app  # noqa: F401 - fixture
from services.lab_custodian import asset_maintenance, it_assets
from services.lab_custodian import cleaning_schedules as rules
from test_asset_imports import _asset, _confirm, _upload, _xlsx, world  # noqa: F401 - fixture

HEAD = ["Property No.", "Description", "Date Acquired"]
FILE = [HEAD, ["ZZ-PC-1", "CPU (ACER)", "05/01/2023"], ["ZZ-AC-1", "FLOOR MOUNTED (4.0HP) DAIKIN", "02/10/2023"], ["ZZ-PR-1", "Printer (EPSON)", "02/10/2023"],
        ["ZZ-PJ-1", "Projector (EPSON)", "02/10/2023"], ["ZZ-PT-1", "Printer Table", "02/10/2023"]]


# ------------------------------------------------------------------ the dates
@pytest.mark.parametrize("start, interval, today, due", [
    (date(2023, 5, 1), -1, date(2026, 12, 30), date(2027, 1, 4)),    # a Monday: the next Monday
    (date(2023, 5, 1), -1, date(2026, 12, 28), date(2026, 12, 28)),  # today
    (date(2023, 2, 10), 6, date(2026, 12, 30), date(2027, 2, 10)),
    (date(2023, 8, 31), 6, date(2026, 2, 28), date(2026, 2, 28)),    # the last day of a shorter month
    (date(2026, 12, 30), -1, date(2026, 12, 30), date(2027, 1, 6)),  # acquired today: not due today
    (date(2027, 3, 1), 6, date(2026, 12, 30), date(2027, 9, 1))])
def test_the_next_date_is_counted_from_the_acquisition_date(start, interval, today, due):
    assert rules.next_due(start, interval, today) == due


def test_the_dates_that_passed():
    assert rules.dates_before(date(2023, 8, 31), 6, date(2025, 3, 1)) == [date(2024, 2, 29), date(2024, 8, 31), date(2025, 2, 28)]
    assert rules.dates_before(date(2026, 12, 1), -1, date(2026, 12, 22)) == [date(2026, 12, 8), date(2026, 12, 15)]


# ------------------------------------------------------------------ from the file to the pages
@pytest.fixture
def clean(world, monkeypatch):  # noqa: F811
    """Without schedules and assets of others: they would decide which schedule is that of the PCs."""
    from database.connection import db
    from database.models import AdminActivityLog, AssetMaintenance, ItAsset, MaintenanceSchedule
    from services.shared import audit
    monkeypatch.setattr(audit, "log_event", lambda action, category="USER", remarks="", **kw: db.session.add(
        AdminActivityLog(action=action, category=category, remarks=remarks)))
    for model in (AssetMaintenance, MaintenanceSchedule, ItAsset):
        db.session.query(model).delete()
    db.session.commit()
    return world


def _item(number):
    from database.connection import db
    from database.models import AssetMaintenance
    return db.session.get(AssetMaintenance, _asset(number).asset_id)


def _post(client, url, page="/my/maintenance/scheduling", **data):
    token = re.search(r'name="csrf_token" value="([^"]+)"', client.get(page).get_data(as_text=True))[1]
    return client.post(url, data={"csrf_token": token, **data})


def _set(client, *rows, new=("", "", "months"), **more):
    """Save Scheduling. rows: (name, length, unit)."""
    return _post(client, "/my/maintenance/scheduling", name=[r[0] for r in rows], length=[r[1] for r in rows], unit=[r[2] for r in rows],
                 new_name=new[0], new_length=new[1], new_unit=new[2], **more)


def _place(client):
    """A new laboratory with every PC and Mac that is in none."""
    from database.models import Laboratory
    from services.lab_custodian import laboratories, pc_distribution
    laboratories.forget_records()
    ids = [pc.asset.asset_id for pc in pc_distribution.unassigned()]
    if ids:
        name = f"ZZ Lab {Laboratory.query.count() + 1}"
        assert _post(client, "/my/laboratories/new", "/my/laboratories/new", name=name, asset=ids).status_code == 302


def _on(number):
    item = _item(number)
    return item.schedule.name if item else None


def test_an_import_schedules_its_pcs_printers_and_air_conditioners(clean):
    _confirm(clean, _upload(clean, _xlsx(FILE)))
    _place(clean)
    pc, aircon, today = _item("ZZ-PC-1"), _item("ZZ-AC-1"), it_assets.today()
    assert (pc.schedule.name, asset_maintenance.every(pc.schedule.interval_months)) == ("Windows PC", "Every week")
    assert (aircon.schedule.name, asset_maintenance.every(aircon.schedule.interval_months)) == ("Air Conditioner", "Every 6 months")
    assert pc.next_due == rules.next_due(date(2023, 5, 1), -1, today) and aircon.next_due == rules.next_due(date(2023, 2, 10), 6, today)
    printer = _item("ZZ-PR-1")
    assert (printer.schedule.name, asset_maintenance.every(printer.schedule.interval_months)) == ("Printer", "Every 3 months")
    assert printer.next_due == rules.next_due(date(2023, 2, 10), 3, today)
    assert _item("ZZ-PJ-1") is None and _item("ZZ-PT-1") is None  # a projector, and a table for a printer
    page = clean.get("/my/maintenance").get_data(as_text=True)
    assert all(f'value="{kind}"' in page for kind in ("Windows PC", "Printer", "Air Conditioner")) and "without a maintenance schedule" not in page


def test_a_printer_is_found_by_its_model_or_by_another_column_of_the_file(clean):
    rows = [["Property No.", "Description", "Item", "Brand", "Date Acquired"],
            ["ZZ-1", "EPSON L3210", "", "", "2023"], ["ZZ-2", "L5290 black", "", "Epson", "2023"], ["ZZ-3", "Color, A4, wireless", "Printer", "HP", "2023"],
            ["ZZ-4", "EPSON EB-X06", "Projector", "Epson", "2023"], ["ZZ-5", "EPSON 003 ink bottle", "Printer supplies", "Epson", "2023"],
            ["ZZ-6", "EPSON black", "Projector", "", "2023"], ["ZZ-7", "Plastic chair", "Furniture", "", "2023"]]
    _confirm(clean, _upload(clean, _xlsx(rows)))
    _place(clean)
    found = {n: _item(f"ZZ-{n}") for n in range(1, 8)}
    assert [n for n, item in found.items() if item] == [1, 2, 3]
    assert {item.schedule.name for item in found.values() if item} == {"Printer"}  # only the year is known
    page = clean.get("/my/it-assets").get_data(as_text=True)
    assert page.count('data-fact-type="Printer"') == 3 and page.count('data-fact-type="Projector"') == 2


def test_past_dates_are_shown_but_never_saved_as_done(clean):
    from database.models import MaintenanceRecord
    _confirm(clean, _upload(clean, _xlsx(FILE)))
    _place(clean)
    aircon = _asset("ZZ-AC-1")
    past = rules.dates_before(date(2023, 2, 10), 6, it_assets.today())
    assert MaintenanceRecord.query.filter_by(asset_id=aircon.asset_id).count() == 0
    url = f"/my/maintenance/items/{aircon.asset_id}/dates"
    assert clean.get(url).get_data(as_text=True).count("No Record") == len(past)
    assert f"{len(past)} without a record" in clean.get(f"/my/maintenance/items/{aircon.asset_id}").get_data(as_text=True)
    done = it_assets.today()
    sent = _post(clean, "/my/maintenance/record", asset=aircon.asset_id, listed=aircon.asset_id, done_on=done.isoformat(), work_done="Cleaned", condition="Good")
    assert sent.status_code == 302 and _item("ZZ-AC-1").next_due == asset_maintenance.add_months(done, 6)
    page = clean.get(url).get_data(as_text=True)
    assert page.count("No Record") == len(past) and page.count(">Done<") == 1


def test_a_person_can_change_everything_and_an_import_keeps_it(clean):
    _confirm(clean, _upload(clean, _xlsx(FILE)))
    _place(clean)
    schedule, pc = _item("ZZ-PC-1").schedule_id, _asset("ZZ-PC-1").asset_id
    _set(clean, ("Windows PC", "2", "weeks"))
    item = _item("ZZ-PC-1")
    assert (item.schedule.name, item.schedule.interval_months) == ("Windows PC", -2)
    assert item.next_due == rules.next_due(date(2023, 5, 1), -2, it_assets.today())  # counted again

    more = [HEAD, ["ZZ-PC-1", "CPU (ACER)", "05/01/2023"], ["ZZ-PC-2", "CPU (HP)", "2024"]]
    _confirm(clean, _upload(clean, _xlsx(more)))
    _place(clean)
    second = _item("ZZ-PC-2").schedule
    assert _item("ZZ-PC-1").schedule_id == schedule == second.schedule_id
    assert (second.name, second.interval_months) == ("Windows PC", -2)  # the interval that a person gave
    assert _item("ZZ-PC-2").next_due == rules.next_due(date(2024, 1, 1), -2, it_assets.today())  # only the year is known

    _post(clean, "/my/maintenance/assign", asset=pc, schedule="none", next_due="")
    _confirm(clean, _upload(clean, _xlsx(more), "again.xlsx"))
    _place(clean)
    assert _item("ZZ-PC-1") is None and _item("ZZ-PC-2") is not None  # taken off: stays off


def test_the_remaining_days_have_their_own_row(clean):
    _confirm(clean, _upload(clean, _xlsx(FILE)))
    _place(clean)
    pc, schedule, today = _asset("ZZ-PC-1").asset_id, _item("ZZ-PC-1").schedule_id, it_assets.today()
    for days, text in ((1, "1 day"), (200, "200 days"), (0, "Due today"), (-5, "5 days overdue")):
        due = today + timedelta(days=days)
        _post(clean, "/my/maintenance/assign", asset=pc, schedule=schedule, next_due=due.isoformat())
        for url in (f"/my/maintenance/items/{pc}", f"/my/maintenance/items/{pc}/dates"):
            page = clean.get(url).get_data(as_text=True)
            assert f"<dt>Next Due</dt><dd>{asset_maintenance.day_text(due)}</dd>" in page, (url, days)
            left = re.search(r"<dt>Days Remaining</dt><dd>(.*?)</dd>", page)
            if days > 0 or url.endswith("/dates"):
                assert re.sub(r"<[^>]+>", "", left[1]) == text, (url, days)
            else:  # the Status of the page says it: not said again beside the date
                status = re.search(r"<dt>Status</dt><dd>(.*?)</dd>", page)[1]
                assert left is None and re.sub(r"<[^>]+>", "", status) == text, (url, days)


def test_an_unreadable_import_report_never_breaks_the_asset_page(clean):
    from database.connection import db
    from database.models import ItAssetImport
    _confirm(clean, _upload(clean, _xlsx(FILE)))
    _place(clean)
    db.session.query(ItAssetImport).update({"report": "not readable"})
    db.session.commit()
    page = clean.get(f"/my/maintenance/items/{_asset('ZZ-PC-1').asset_id}")
    assert page.status_code == 200 and "without a record" in page.get_data(as_text=True)


def test_the_items_of_a_notification_are_recorded_one_at_a_time_each_with_its_condition(clean):
    from database.models import MaintenanceRecord
    more = [HEAD, ["ZZ-PC-1", "CPU (ACER)", "05/01/2023"], ["ZZ-PC-2", "CPU (HP)", "05/01/2023"], ["ZZ-PC-3", "CPU (HP)", "05/01/2023"]]
    _confirm(clean, _upload(clean, _xlsx(more)))
    _place(clean)
    one, two, three = (_asset(f"ZZ-PC-{n}").asset_id for n in (1, 2, 3))
    plan, today = _item("ZZ-PC-1").schedule_id, it_assets.today()
    url = f"/my/maintenance/record?plan={plan}&whole=1"
    page = clean.get(url).get_data(as_text=True)
    assert page.count(">Mark as Done<") == 3 and 'type="checkbox" name="asset"' not in page and "Save Record" not in page
    sent = {"listed": f"{one},{two},{three}", "plan": plan, "done_on": today.isoformat(), "work_done": "Cleaned",
            f"condition_{one}": "Good", f"condition_{two}": "For Repair", f"remarks_{two}": "Broken fan"}

    # Several at once: refused, nothing is saved.
    assert _post(clean, "/my/maintenance/record", asset=[one, two], **sent).status_code == 400
    assert MaintenanceRecord.query.filter(MaintenanceRecord.asset_id.in_([one, two, three])).count() == 0

    token = re.search(r'name="csrf_token" value="([^"]+)"', page)[1]
    saved = clean.post("/my/maintenance/record", data={"csrf_token": token, "only": two, **sent}, headers={"X-Requested-With": "fetch"})
    due = asset_maintenance.next_date(today, -1)
    assert saved.status_code == 200 and asset_maintenance.day_text(due) in saved.get_json()["next_due"]
    record = MaintenanceRecord.query.filter(MaintenanceRecord.asset_id.in_([one, two, three])).one()
    assert (record.asset_id, record.condition, record.remarks) == (two, "For Repair", "Broken fan")
    assert 'name="performed_by"' not in page and record.performed_by == record.recorded_by_name  # the user who records it
    assert _asset("ZZ-PC-2").condition == "For Repair" and _asset("ZZ-PC-1").condition != "Good" and _item("ZZ-PC-2").next_due == due
    page = clean.get(url).get_data(as_text=True)
    assert page.count(">Mark as Done<") == 2 and page.count(">Done<") == 1

    wrong = clean.post("/my/maintenance/record", data={"csrf_token": token, "only": one, **sent, "work_done": ""}, headers={"X-Requested-With": "fetch"})
    assert wrong.status_code == 422 and "Enter the work done" in wrong.get_json()["error"]
    wrong = clean.post("/my/maintenance/record", data={"csrf_token": token, "only": one, **sent, f"condition_{one}": " "}, headers={"X-Requested-With": "fetch"})
    assert wrong.status_code == 422 and "Enter the condition after" in wrong.get_json()["error"]
    assert _post(clean, "/my/maintenance/record", only=one, **sent).status_code == 302  # without JavaScript
    assert _asset("ZZ-PC-1").condition == "Good"


def test_ticked_items_share_one_record_form_and_record_is_for_its_item_only(clean):
    from database.connection import db
    from database.models import MaintenanceRecord
    _confirm(clean, _upload(clean, _xlsx([HEAD, *[[f"ZZ-PC-{n}", "CPU (ACER)", "05/01/2023"] for n in (1, 2, 3)]])))
    _place(clean)
    one, two, three = (_asset(f"ZZ-PC-{n}").asset_id for n in (1, 2, 3))
    for n in (1, 2):
        _asset(f"ZZ-PC-{n}").condition = "GC"
    db.session.commit()
    today = it_assets.today()

    def shown(*ids):
        page = clean.get("/my/maintenance/record", query_string={"asset": ids}).get_data(as_text=True)
        return page, re.search(r'<input[^>]* name="condition"[^>]*>', page)[0]
    page, field = shown(one, two)
    assert page.index("Items Maintained (2)") < page.index("Maintenance Details") and page.count(">Save Record<") == 1 and "Mark as Done" not in page and 'name="listed"' not in page
    assert 'placeholder="GC"' in field and 'placeholder="Select or enter the condition"' in shown(one, two, three)[1]  # not all have the same one
    sent = {"done_on": today.isoformat(), "work_done": "Cleaned", "remarks": "Dusty fans"}
    refused = _post(clean, "/my/maintenance/record", asset=[one, two], **sent)
    assert refused.status_code == 400 and "Items Maintained (2)" in refused.get_data(as_text=True) and MaintenanceRecord.query.count() == 0
    saved = _post(clean, "/my/maintenance/record", asset=[one, two], back="q=cpu", condition="Good", **sent)
    assert saved.status_code == 302 and saved.location.endswith("/my/maintenance?q=cpu")
    records = {r.asset_id: (r.done_on, r.condition, r.work_done, r.remarks) for r in MaintenanceRecord.query}
    assert records == dict.fromkeys((one, two), (today, "Good", "Cleaned", "Dusty fans"))
    assert _asset("ZZ-PC-1").condition == _asset("ZZ-PC-2").condition == "Good" and _asset("ZZ-PC-3").condition != "Good"
    assert _item("ZZ-PC-1").next_due == _item("ZZ-PC-2").next_due == today + timedelta(weeks=1)

    assert "Item Maintained" in shown(three)[0]  # Record on a row
    _post(clean, "/my/maintenance/record", asset=three, condition="For Repair", **sent)
    assert MaintenanceRecord.query.count() == 3 and _asset("ZZ-PC-3").condition == "For Repair" and _asset("ZZ-PC-1").condition == "Good"


def test_the_condition_after_is_required_and_the_field_shows_the_present_one(clean):
    from database.connection import db
    from database.models import MaintenanceRecord
    _confirm(clean, _upload(clean, _xlsx([HEAD, ["ZZ-PC-1", "CPU (ACER)", "05/01/2023"]])))
    _place(clean)
    pc = _asset("ZZ-PC-1").asset_id
    field = lambda: re.search(r'<input[^>]* name="condition"[^>]*>', clean.get(f"/my/maintenance/record?asset={pc}").get_data(as_text=True))[0]
    assert " required" in field() and 'placeholder="Select or enter the condition"' in field()  # it has none yet
    _asset("ZZ-PC-1").condition = "GC"
    db.session.commit()
    assert 'placeholder="GC"' in field() and 'value=""' in field() and 'data-choices="GC|For Repair|For Condemn"' in field()
    assert [it_assets.condition_state(one) for one in asset_maintenance.CONDITIONS] == [1, 2, 3]  # an item For Condemn can be condemned
    sent = {"asset": pc, "listed": pc, "done_on": it_assets.today().isoformat(), "work_done": "Cleaned"}
    refused = _post(clean, "/my/maintenance/record", **sent)
    assert refused.status_code == 400 and "Enter the condition after the maintenance." in refused.get_data(as_text=True)
    assert _post(clean, "/my/maintenance/record", **sent, condition="gc", remarks="Fan replaced").status_code == 302
    assert (MaintenanceRecord.query.filter_by(asset_id=pc).one().condition, _asset("ZZ-PC-1").condition) == ("GC", "GC")
    latest = clean.get(f"/my/maintenance/items/{pc}").get_data(as_text=True).split(">Latest Maintenance<")[1]
    assert re.search(r"<dt>Remarks</dt><dd>\s*Fan replaced", latest)
    record = MaintenanceRecord.query.filter_by(asset_id=pc).one()
    for page in (latest, clean.get(f"/my/maintenance/records/{record.record_id}").get_data(as_text=True).split(">Work</h4>")[1]):
        assert re.findall(r"<dt>([^<]+)</dt>", page)[:5] == ["Date Done", "Performed By", "Condition", "Work Done", "Remarks"]


def test_the_page_of_a_pc_shows_when_its_serviceable_life_ends(clean):
    _confirm(clean, _upload(clean, _xlsx(MIXED)))
    _place(clean)
    pc = _asset("ZZ-PC-1")
    ends = f"05/01/{2023 + it_assets.serviceable_life_years()}"
    for url in (f"/my/laboratories/stations/{pc.station_id}/view", f"/my/it-assets/{pc.asset_id}", f"/my/maintenance/items/{pc.asset_id}"):
        assert re.search(rf"<dt>Serviceable Until</dt>\s*<dd[^>]*>{ends}</dd>", clean.get(url).get_data(as_text=True)), url


def test_edit_keeps_the_page_and_its_buttons_and_opens_only_the_fields(clean):
    _confirm(clean, _upload(clean, _xlsx(MIXED)))
    _place(clean)
    pc = _asset("ZZ-PC-1")
    item, upkeep, station = f"/my/it-assets/{pc.asset_id}", f"/my/maintenance/items/{pc.asset_id}", f"/my/laboratories/stations/{pc.station_id}"
    names = ("Transfer", "View Laboratory", "Maintenance History", "Record Maintenance", "Change Schedule")

    def buttons(page):
        shown = re.sub(r"<svg.*?</svg>", "", page, flags=re.S)
        return [name for name in names if re.search(rf'class="schedule-btn[^>]*>\s*{name}', shown)]
    for view, edit, count in ((item, f"{item}/edit", 4), (upkeep, f"{item}/edit?origin=maintenance", 4), (f"{station}/view", station, 2)):
        shown, page = (clean.get(url).get_data(as_text=True) for url in (view, edit))
        assert buttons(page) == buttons(shown) and len(buttons(page)) == count, (edit, buttons(shown), buttons(page))
        assert re.search(r'<button type="submit" form="edit-item"[^>]*>Save</button>', page) and ">Cancel</a>" not in page and "> Edit</a>" not in page
        assert "data-guard-always" in page and "data-guard-always" not in shown
    page = clean.get(f"{item}/edit").get_data(as_text=True)
    assert 'id="sec-property"' in page and 'name="condition"' in page
    assert 'id="sec-laboratory"' not in page and 'id="sec-maintenance"' not in page


def test_a_pc_opened_from_its_laboratory_stays_on_its_page(clean):
    _confirm(clean, _upload(clean, _xlsx(MIXED)))
    _place(clean)
    pc = _asset("ZZ-PC-1")
    item, page = f"/my/it-assets/{pc.asset_id}", f"/my/laboratories/stations/{pc.station_id}/view"
    back = clean.get(f"{item}?station={pc.station_id}")
    assert back.status_code == 302 and back.location.endswith(page)
    assert "View Laboratory" in clean.get(item).get_data(as_text=True)  # from IT Equipment Management
    opened = clean.get(f"{item}?lab={pc.station.lab_id}").get_data(as_text=True)
    assert "View Laboratory" not in opened and "View Laboratory" not in clean.get(page).get_data(as_text=True)


def test_maintenance_is_recorded_from_the_page_of_a_pc(clean):
    from database.models import MaintenanceRecord
    _confirm(clean, _upload(clean, _xlsx([*MIXED, ["ZZ-PC-8", "CPU (HP)", "05/01/2023"]])))
    _place(clean)
    pc = _asset("ZZ-PC-1")
    asset_id, page = pc.asset_id, f"/my/laboratories/stations/{pc.station_id}/view"
    form = f"/my/maintenance/record?asset={asset_id}&amp;origin=station"
    assert form in clean.get(page).get_data(as_text=True)
    assert form in clean.get(page.removesuffix("/view")).get_data(as_text=True)  # also on its Edit page
    opened = clean.get(form.replace("&amp;", "&")).get_data(as_text=True)
    assert f'href="{page}"' in opened and 'name="origin" value="station"' in opened
    fields = dict(re.findall(r'name="(pc_version[^"]*)" value="([^"]+)"', opened))
    saved = _post(clean, "/my/maintenance/record", asset=asset_id, origin="station", done_on=it_assets.today().isoformat(), work_done="Cleaned",
                  condition="GC", **fields)
    assert saved.status_code == 302 and saved.location.endswith(page) and MaintenanceRecord.query.count() == 1


def test_the_components_of_a_pc_are_assessed_with_its_maintenance(clean):
    from database.models import AdminActivityLog, MaintenanceRecord
    from services.lab_custodian import laboratories as labs
    _confirm(clean, _upload(clean, _xlsx([*MIXED, ["ZZ-PC-8", "CPU (HP)", "05/01/2023"]])))
    _place(clean)
    one, two = _asset("ZZ-PC-1").asset_id, _asset("ZZ-PC-2").asset_id
    say = lambda query: clean.get(f"/my/maintenance/record?{query}").get_data(as_text=True)
    version = lambda page: re.search(r'name="pc_version[^"]*" value="([^"]+)"', page)[1]
    kept = lambda number: (_asset(number).station.details or {}).get(labs.STATUS)
    page = say(f"asset={one}")
    assert re.findall(r'<h3 id="sec-[^"]+">([^<]+)</h3>', page) == ["Item Maintained", "Components", "Maintenance Details"]
    assert page.count('<option value="Working" selected>') == 15 and "No Change" not in page
    aircon = next(asset for asset in it_assets.ItAsset.query if labs.slot_for(asset) != "system_unit")
    assert "sec-components" not in say(f"asset={aircon.asset_id}") and "sec-components" not in say(f"asset={one}&asset={aircon.asset_id}")
    sent = {"done_on": it_assets.today().isoformat(), "work_done": "Cleaned"}
    everything = {f"status_{key}": "Working" for key, _ in labs.components_of(_asset("ZZ-PC-1").station.lab)}

    def refused(said, **more):
        answer = _post(clean, "/my/maintenance/record", asset=one, **{**sent, "condition": "GC", "pc_version": version(page), **everything, **more})
        assert answer.status_code == 400 and said in answer.get_data(as_text=True), said
        return answer.get_data(as_text=True)
    refused("State the issue of the Mouse.", status_mouse="Not Working")
    again = refused("The condition cannot be GC while the Cooling Fan is Not Working.", status_part_fan="Not Working", issue_part_fan="Noisy")
    assert 'value="Noisy"' in again and version(again) == version(page)
    refused("were changed by someone else", pc_version="1:old")
    assert MaintenanceRecord.query.count() == 0 and not kept("ZZ-PC-1")
    saved = _post(clean, "/my/maintenance/record", asset=one, **sent, condition="For Repair", pc_version=version(page), **{
        **everything, "status_part_fan": "Not Working", "issue_part_fan": "Noisy", "status_mouse": "Missing"})
    assert saved.status_code == 302 and _asset("ZZ-PC-1").condition == "For Repair" == MaintenanceRecord.query.one().condition
    assert {key: kept("ZZ-PC-1")[key] for key in ("part_fan", "part_fan.issue", "mouse")} == {"part_fan": "Not Working", "part_fan.issue": "Noisy", "mouse": "Missing"}
    assert AdminActivityLog.query.filter(AdminActivityLog.remarks.contains("Mouse changed from")).count() == 1

    # several share one form: only what is chosen is given to them
    page = say(f"asset={one}&asset={two}")
    assert page.count(">No Change<") == 15 and "pc_version" not in page
    assert _post(clean, "/my/maintenance/record", asset=[one, two], **sent, condition="GC", status_part_fan="Working", status_ups="Not Applicable").status_code == 302
    assert (kept("ZZ-PC-1"), kept("ZZ-PC-2")) == ({"mouse": "Missing", "ups": "Not Applicable"}, {"ups": "Not Applicable"})
    assert _asset("ZZ-PC-1").condition == _asset("ZZ-PC-2").condition == "GC"

    # one at a time, from a notification: the components of a PC open under its row
    plan = _item("ZZ-PC-1").schedule_id
    assert f'data-parts-open="/my/maintenance/record/components/{two}"' in say(f"plan={plan}&whole=1") or "Done<" in say(f"plan={plan}&whole=1")
    part = clean.get(f"/my/maintenance/record/components/{two}").get_data(as_text=True)
    assert f'name="status_mouse_{two}"' in part and clean.get(f"/my/maintenance/record/components/{aircon.asset_id}").status_code == 404
    row = {"listed": f"{one},{two}", "only": two, **sent, f"condition_{two}": "GC", f"pc_version_{two}": version(part), f"status_mouse_{two}": "Missing", f"status_keyboard_{one}": "Missing"}
    assert _post(clean, "/my/maintenance/record", **row).status_code == 302
    assert kept("ZZ-PC-2") == {"ups": "Not Applicable", "mouse": "Missing"} and "keyboard" not in kept("ZZ-PC-1")


def test_items_are_always_listed_laboratory_by_laboratory(clean):
    from database.connection import db
    from database.models import ItAsset, LabStation, Laboratory
    pcs = [[f"ZZ-PC-{n}", "CPU (ACER)", "05/01/2023"] for n in range(1, 7)]
    _confirm(clean, _upload(clean, _xlsx([HEAD, *pcs])))
    _place(clean)
    ItAsset.query.update({"station_id": None, "station_slot": None})
    # PC 1 in Laboratory 10, PCs 2 and 3 in Laboratory 2, PC 4 in Laboratory 1; 5 and 6 only have a Location.
    for name, numbers in (("ZZ Laboratory 10", [1]), ("ZZ Laboratory 2", [3, 2]), ("ZZ Laboratory 1", [4])):
        lab = Laboratory(name=name)
        db.session.add(lab)
        for at, n in enumerate(numbers):
            station = LabStation(name=f"PC {at + 1}", position=at)
            lab.stations.append(station)
            db.session.flush()
            _asset(f"ZZ-PC-{n}").station_id = station.station_id
    for n, place in ((5, "Room 12"), (6, "Room 3")):
        _asset(f"ZZ-PC-{n}").location = place
    plan = _item("ZZ-PC-1").schedule_id
    for item in asset_maintenance.AssetMaintenance.query.filter_by(schedule_id=plan):
        item.next_due = it_assets.today()
    db.session.commit()
    everything = "&".join(f"asset={a.asset_id}" for a in ItAsset.query)
    for url in ("/my/maintenance", f"/my/maintenance?schedule={plan}", f"/my/maintenance/record?plan={plan}&whole=1", f"/my/maintenance/record?{everything}"):
        found = re.findall(r'class="asset-number">ZZ-PC-(\d)<', clean.get(url).get_data(as_text=True))
        assert found == ["4", "2", "3", "1", "6", "5"], url


def test_work_to_do_is_shown_nowhere_and_work_done_is_left_to_the_user(clean):
    _confirm(clean, _upload(clean, _xlsx(FILE)))
    _place(clean)
    schedule, pc = _item("ZZ-PC-1").schedule_id, _asset("ZZ-PC-1").asset_id
    for url in ("/my/maintenance", "/my/maintenance/scheduling", f"/my/maintenance?schedule={schedule}"):
        assert "work to do" not in clean.get(url).get_data(as_text=True).lower(), url
    _item("ZZ-PC-1").schedule.tasks = "Clean the system unit"  # saved with the schedules made before
    for url in (f"/my/maintenance/record?asset={pc}", f"/my/maintenance/record?plan={schedule}&whole=1"):
        field = re.search(r'<textarea id="mt-work"([^>]*)>(.*?)</textarea>', clean.get(url).get_data(as_text=True), re.S)
        assert " required" in field[1] and field[2] == "", url


def test_a_new_file_adds_records_for_new_items_and_keeps_those_of_existing_ones(clean):
    from database.models import MaintenanceRecord, MaintenanceSchedule
    _confirm(clean, _upload(clean, _xlsx([HEAD, ["ZZ-PC-1", "CPU (ACER)", "05/01/2023"], ["ZZ-PC-2", "CPU (ACER)", "05/01/2023"]])))
    _place(clean)
    done, one = it_assets.today() - timedelta(days=2), _asset("ZZ-PC-1").asset_id
    _post(clean, "/my/maintenance/record", asset=one, listed=one, done_on=done.isoformat(), work_done="Cleaned", condition="Good")

    def kept():
        return [(i.schedule_id, i.schedule.name, i.schedule.interval_months, i.next_due) for i in (_item("ZZ-PC-1"), _item("ZZ-PC-2"))]

    def past():
        return [d["due"] for d in rules.timeline(_asset("ZZ-PC-2"))]
    before, dates = kept(), past()
    # The next file has the same PCs with other dates (one with its number written another way), and two new ones.
    more = [HEAD, ["zz-pc-1", "CPU (ACER)", "06/14/2024"], [" ZZ-PC-2 ", "CPU (ACER)", "06/14/2023"], ["ZZ-PC-3", "CPU (HP)", "06/14/2024"], ["ZZ-PC-4", "CPU (HP)", "06/17/2024"]]
    _confirm(clean, _upload(clean, _xlsx(more), "second.xlsx"))
    _place(clean)
    assert kept() == before and past() == dates
    record = MaintenanceRecord.query.filter_by(asset_id=one).one()
    assert (record.done_on, record.condition, before[0][3]) == (done, "Good", done + timedelta(weeks=1))
    new = _item("ZZ-PC-3")
    assert new.schedule.name == "Windows PC" and _on("ZZ-PC-4") == "Windows PC" and new.schedule_id == before[0][0]
    today = it_assets.today()
    assert (new.next_due, _item("ZZ-PC-4").next_due) == tuple(rules.next_due(date(2024, 6, d), -1, today) for d in (14, 17))

    # The same file again: nothing is new. A third one with a PC of another date, and one of a date that has its record already.
    _confirm(clean, _upload(clean, _xlsx(more), "second-again.xlsx"))
    _place(clean)
    assert kept() == before and MaintenanceSchedule.query.count() == 4
    _confirm(clean, _upload(clean, _xlsx(more + [["ZZ-PC-5", "CPU (HP)", "01/05/2025"], ["ZZ-PC-6", "CPU (HP)", "06/14/2024"]]), "third.xlsx"))
    _place(clean)
    assert _on("ZZ-PC-5") == "Windows PC" and kept() == before and MaintenanceSchedule.query.count() == 4
    assert _item("ZZ-PC-6").schedule_id == new.schedule_id


def test_a_date_chosen_by_a_person_stays_when_the_interval_changes(clean):
    _confirm(clean, _upload(clean, _xlsx(FILE)))
    _place(clean)
    schedule, pc = _item("ZZ-PC-1").schedule_id, _asset("ZZ-PC-1").asset_id
    chosen = rules.next_due(date(2023, 5, 1), -1, it_assets.today()) + timedelta(days=3)
    _post(clean, "/my/maintenance/assign", asset=pc, schedule=schedule, next_due=chosen.isoformat())
    _set(clean, ("Windows PC", "1", "months"))
    assert _item("ZZ-PC-1").next_due == chosen


def test_assets_imported_before_get_theirs_with_one_button(clean):
    from database.connection import db
    from database.models import AssetMaintenance, MaintenanceSchedule
    _confirm(clean, _upload(clean, _xlsx(FILE)))
    _place(clean)
    for model in (AssetMaintenance, MaintenanceSchedule):
        db.session.query(model).delete()
    db.session.commit()
    page = clean.get("/my/maintenance").get_data(as_text=True)
    assert "<strong>1 Windows PC</strong>, <strong>1 printer</strong> and <strong>1 air conditioner</strong> without" in page
    assert _post(clean, "/my/maintenance/set-up").status_code == 302
    assert _item("ZZ-PC-1").next_due == rules.next_due(date(2023, 5, 1), -1, it_assets.today()) and _item("ZZ-AC-1") is not None and _item("ZZ-PR-1") is not None
    assert "without a maintenance schedule" not in clean.get("/my/maintenance").get_data(as_text=True)


def test_the_main_page_lists_every_item_with_its_own_filters(clean):
    from database.connection import db
    _confirm(clean, _upload(clean, _xlsx([*FILE, ["ZZ-PC-2", "CPU (HP)", "2024"]])))
    _place(clean)

    def listed(query=""):
        page = clean.get(f"/my/maintenance{query}").get_data(as_text=True)
        return page, set(re.findall(r'class="asset-number">([^<]+)<', page))
    pc, aircon, today = _item("ZZ-PC-1"), _item("ZZ-AC-1"), it_assets.today()
    aircon.next_due, pc.next_due = today, today - timedelta(days=1)
    _item("ZZ-PC-2").next_due = today + timedelta(days=5)  # not soon: PCs are cleaned every week
    _item("ZZ-PR-1").next_due = today + timedelta(days=5)
    db.session.commit()
    plan, aircon_id = pc.schedule_id, aircon.asset_id
    page, numbers = listed()
    assert numbers == {"ZZ-PC-1", "ZZ-PC-2", "ZZ-AC-1", "ZZ-PR-1"} and "1 due today" in page and "1 overdue" in page
    assert page.count("> Record</a>") == 4 and 'href="/my/maintenance/scheduling"' in page and "Add Maintenance" not in page and "All Locations" not in page
    for query, found in ((f"?schedule={plan}", {"ZZ-PC-1", "ZZ-PC-2"}), ("?status=overdue", {"ZZ-PC-1"}), ("?status=today", {"ZZ-AC-1"}), ("?status=soon", {"ZZ-PR-1"}),
                         ("?status=ok", {"ZZ-PC-2"}), ("?q=floor+cpu", {"ZZ-PC-1", "ZZ-PC-2", "ZZ-AC-1"}), (f"?schedule={plan}&status=ok", {"ZZ-PC-2"})):
        assert listed(query)[1] == found, query
    names = re.findall(r'<option value="[^"]*"[^>]*>\s*([^<]*?)\s*</option>', re.search(r'<select[^>]*name="kind".*?</select>', listed()[0], re.S)[0])
    assert [re.sub(r"\s*\(?\d+\)?$", "", name) for name in names] == ["All Equipment", "Windows PC", "Printer", "Air Conditioner"]  # not Mac: there is none
    assert listed("?kind=PC")[1] == {"ZZ-PC-1", "ZZ-PC-2"} and listed("?kind=None")[1] == set()
    assert clean.get("/my/maintenance/export?kind=PC").status_code == 200
    old = clean.get(f"/my/maintenance/{plan}?status=overdue")
    assert old.status_code == 302 and old.location.endswith(f"/my/maintenance?status=overdue&schedule={plan}")
    sent = _post(clean, "/my/maintenance/record", asset=aircon_id, listed=aircon_id, back="status=today", done_on=today.isoformat(), work_done="Cleaned", condition="Good")
    assert sent.location.endswith("/my/maintenance?status=today")  # back to the list as it was filtered
    assert clean.get("/my/maintenance/export?status=overdue").status_code == 200


def test_a_filter_of_the_list_takes_several_choices(clean):
    from io import BytesIO
    from openpyxl import load_workbook
    _confirm(clean, _upload(clean, _xlsx([*FILE, ["ZZ-PC-2", "CPU (HP)", "2024"]])))
    _place(clean)

    def listed(query):
        page = clean.get(f"/my/maintenance?{query}").get_data(as_text=True)
        chosen = re.findall(r'<option value="([^"]+)"[^>]* selected>', re.search(r'<select[^>]*name="kind".*?</select>', page, re.S)[0])
        return set(re.findall(r'class="asset-number">([^<]+)<', page)), chosen
    both = "kind=Printer%7C%7CAir+Conditioner"
    assert listed(both) == ({"ZZ-PR-1", "ZZ-AC-1"}, ["Printer", "Air Conditioner"])
    assert listed("kind=Printer&kind=Air+Conditioner")[0] == {"ZZ-PR-1", "ZZ-AC-1"}
    assert listed(both + "&q=ZZ-PR-1")[0] == {"ZZ-PR-1"}  # together with the search and the other filters, as before
    assert listed("kind=Printer%7C%7CNone")[0] == {"ZZ-PR-1"}
    sheet = load_workbook(BytesIO(clean.get(f"/my/maintenance/export?{both}").data)).worksheets[0]
    assert {str(cell) for row in sheet.iter_rows(values_only=True) for cell in row if str(cell).startswith("ZZ-")} == {"ZZ-PR-1", "ZZ-AC-1"}


def test_the_list_and_its_export_show_the_pc_number(clean):
    from io import BytesIO
    from openpyxl import load_workbook
    _confirm(clean, _upload(clean, _xlsx([*FILE, ["ZZ-PC-2", "CPU (HP)", "2024"]])))
    _place(clean)

    def shown(query=""):
        page = clean.get(f"/my/maintenance{query}").get_data(as_text=True)
        numbers = re.findall(r'class="asset-number">([^<]+)<', page)
        return page, dict(zip(numbers, re.findall(r'data-label="PC Number">([^<]*)<', page)))
    expected = {f"ZZ-PC-{n}": _asset(f"ZZ-PC-{n}").station.name for n in (1, 2)}
    page, found = shown()
    assert ">PC Number</th>" in page and found == {**expected, "ZZ-AC-1": "—", "ZZ-PR-1": "—"}
    assert shown("?kind=Windows+PC")[1] == expected
    assert "PC Number" not in shown("?kind=Printer")[0]  # no PC in the list: no empty column
    states = lambda page: re.findall(r'data-label="PC Status"><div>\s*(?:<span class="status-mark"><span [^>]+></span>)?([^<]+)<', page)
    assert sorted(states(page)) == ["Complete", "Complete", "—", "—"] and "Description" not in page
    assert "PC Status" not in shown("?kind=Printer")[0]

    pair = "&".join(f"asset={_asset(number).asset_id}" for number in expected)  # the form of the ticked items, and that of a notification
    for form in (pair, f"plan={_item('ZZ-PC-1').schedule_id}&whole=1"):
        page = clean.get(f"/my/maintenance/record?{form}").get_data(as_text=True)
        assert sorted(re.findall(r'data-label="PC Number">([^<]*)<', page)) == sorted(expected.values()), form
    assert "PC Number" not in clean.get(f"/my/maintenance/record?asset={_asset('ZZ-AC-1').asset_id}").get_data(as_text=True)

    def exported(kind):
        sheet = load_workbook(BytesIO(clean.get(f"/my/maintenance/export?kind={kind}").data)).worksheets[0]
        rows = [[str(c) for c in row] for row in sheet.iter_rows(values_only=True)]
        at = next(i for i, row in enumerate(rows) if "Property Number" in row)
        return [dict(zip(rows[at], row)) for row in rows[at + 1:]]
    assert {row["Property Number"]: row["PC Number"] for row in exported("Windows+PC") if row["Property Number"].startswith("ZZ")} == expected
    assert "PC Number" not in exported("Printer")[0] and "PC Status" not in exported("Printer")[0]
    assert {row["PC Status"] for row in exported("Windows+PC") if row["Property Number"].startswith("ZZ")} == {"Complete"}


def test_an_item_opened_from_it_maintenance_has_the_equipment_page_inside_that_panel(clean):
    _confirm(clean, _upload(clean, _xlsx(FILE)))
    aircon = _asset("ZZ-AC-1").asset_id
    listed = clean.get("/my/maintenance?q=floor").get_data(as_text=True)
    assert f'data-open="/my/maintenance/items/{aircon}?back=q%3Dfloor"' in listed
    url = f"/my/maintenance/items/{aircon}?back=q%3Dfloor"
    page = clean.get(url).get_data(as_text=True)
    panels = lambda html: re.findall(r'<h3 id="sec-[^"]+">([^<]+)</h3>', html)
    in_panel = lambda html: re.search(r'href="/my/maintenance"\s+class="sidebar-link active"', html) and html.count('aria-current="page"') == 1
    assert panels(page) == ["Property Information", "Maintenance"] and "Floor Mounted" in page and ">ZZ-AC-1<" in page
    assert in_panel(page)
    assert "Latest Maintenance" in page and "Past Dates" in page and 'href="/my/maintenance?q=floor"' in page
    # Its buttons come back to it.
    sent = {"asset": aircon, "origin": "maintenance", "back": "q=floor"}
    for path in ("/my/maintenance/record", "/my/maintenance/assign", f"/my/maintenance/items/{aircon}/dates", f"/my/maintenance/items/{aircon}/history"):
        assert f'href="{url}"' in clean.get(path, query_string=sent).get_data(as_text=True), path
        assert in_panel(clean.get(path, query_string=sent).get_data(as_text=True)), path
    edit = f"/my/it-assets/{aircon}/edit?back=q%3Dfloor&origin=maintenance"
    assert edit.replace("&", "&amp;") in page
    form = clean.get(edit).get_data(as_text=True)
    assert in_panel(form) and f'href="{url}"' in form
    fields = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)">', form.split("asset-edit-form")[1]))
    edited = clean.post(f"/my/it-assets/{aircon}/edit", data={**fields, "condition": "GC"})
    assert edited.location.endswith(url) and _asset("ZZ-AC-1").condition == "GC"
    saved = _post(clean, "/my/maintenance/record", listed=aircon, done_on=it_assets.today().isoformat(), work_done="Cleaned", condition="Good", **sent)
    assert saved.location.endswith(url)
    assert "Maintenance History (1)" in clean.get(url).get_data(as_text=True)
    kept = "?origin=maintenance&back=q%3Dfloor"
    for path in (f"/my/maintenance/items/{aircon}/dates",):  # a record opened from there stays in the panel
        link = re.search(r'data-open="(/my/maintenance/records/\d+)([^"]*)"', clean.get(path, query_string=sent).get_data(as_text=True))
        assert link[2].replace("&amp;", "&") == kept
    record = clean.get(link[1] + kept).get_data(as_text=True)
    assert in_panel(record) and f'href="{url}"' in record
    assert not in_panel(clean.get(link[1]).get_data(as_text=True))  # from Maintenance History: in that panel
    assert _post(clean, link[1] + "/delete", origin="maintenance", back="q=floor").location.endswith(url)
    full = clean.get(f"/my/it-assets/{aircon}").get_data(as_text=True)  # in IT Equipment Management: its property information
    assert panels(full) == ["Property Information"] and "Latest Maintenance" not in full and f"/my/maintenance/items/{aircon}/history" in full
    assert clean.get("/my/maintenance/items/999999999").status_code == 404


def test_each_item_has_its_own_history_besides_the_one_of_all(clean):
    _confirm(clean, _upload(clean, _xlsx(MIXED)))
    one, two = _asset("ZZ-AC-1").asset_id, _asset("ZZ-AC-2").asset_id
    say = lambda url: clean.get(url).get_data(as_text=True)
    assert "/history" not in say("/my/maintenance?q=floor") and f"/my/maintenance/items/{one}/history" in say(f"/my/maintenance/items/{one}")  # from its page
    for id_, work in ((one, "Filter cleaned"), (two, "Freon recharged")):
        _post(clean, "/my/maintenance/record", asset=id_, listed=id_, done_on=it_assets.today().isoformat(), work_done=work, condition="Good")
    mine = say(f"/my/maintenance/items/{one}/history?origin=asset")
    assert "Filter cleaned" in mine and "Freon recharged" not in mine and "ZZ-AC-2" not in mine
    assert re.search(r'href="/my/it-assets"\s+class="sidebar-link active"', mine) and f'href="/my/it-assets/{one}"' in mine  # stays where the item is
    both = say("/my/maintenance/records?q=ZZ-AC")
    assert "Filter cleaned" in both and "Freon recharged" in both  # the central one
    assert f'href="/my/maintenance/items/{one}?back=q%3Dfloor"' in say(f"/my/maintenance/items/{one}/history?origin=maintenance&back=q%3Dfloor")
    link = re.search(r'data-open="(/my/maintenance/records/\d+)([^"]*)"', mine)
    record = say(link[1] + link[2].replace("&amp;", "&"))
    assert f"/my/maintenance/items/{one}/history" in record and re.search(r'href="/my/it-assets"\s+class="sidebar-link active"', record)
    gone = _post(clean, link[1] + "/delete", origin="asset", history=1)
    assert f"/my/maintenance/items/{one}/history" in gone.location and "No maintenance history yet" in say(gone.location)
    assert clean.get("/my/maintenance/items/999999999/history").status_code == 404


def test_the_view_of_an_item_is_that_of_the_panel_it_was_opened_from(clean):
    from database.models import Laboratory
    _confirm(clean, _upload(clean, _xlsx(MIXED)))
    _place(clean)
    pc, lab = _asset("ZZ-PC-1"), Laboratory.query.filter_by(name="ZZ Lab 1").one().lab_id
    say = lambda url: clean.get(url).get_data(as_text=True)
    panels = lambda html: re.findall(r'<h3 id="sec-[^"]+">([^<]+)</h3>', html)
    item = f"/my/it-assets/{pc.asset_id}"
    pages = {item: ["Property Information"], f"{item}?lab={lab}": ["Property Information", "Laboratory"],
             f"/my/maintenance/items/{pc.asset_id}": ["Property Information", "Maintenance"],
             f"/my/laboratories/stations/{pc.station_id}/view": ["Property Information", "Components"],  # with its laboratory in the first
             f"{item}/edit": ["Property Information"]}
    for url, shown in pages.items():
        page = say(url)
        assert panels(page) == shown, url
        assert "ZZ-PC-1" in page and "CPU (Acer)" in page and "Acquisition Date" in page, url  # which item it is
    first = say(f"/my/laboratories/stations/{pc.station_id}/view").split('id="sec-property"')[1].split("</section>")[0]
    assert re.search(r"<dt>Laboratory</dt><dd><a [^>]+>ZZ Lab 1</a>", first) and "<dt>PC Status</dt>" in first and "PC Number" not in first
    parts = lambda html: re.findall(r'<dt>(?:<(?:label|span)[^>]*>)?([^<]+)<', html.split('id="sec-components"')[1].split("</section>")[0])
    usual = ["System Unit", "Monitor", "Keyboard", "Mouse", "UPS", "Motherboard", "Processor", "Memory (RAM)", "Storage Drive", "Graphics Card",
             "Power Supply", "Cooling Fan", "Power Cable", "Monitor Power Cable", "Display Cable"]
    station = f"/my/laboratories/stations/{pc.station_id}"
    assert parts(say(f"{station}/view")) == parts(say(station)) == usual  # every component, also those without an item
    assert all(f'href="{link}' in say(item) for link in (f"/my/laboratories/{lab}", f"/my/maintenance/items/{pc.asset_id}/history", "/my/maintenance/record?asset="))


# ------------------------------------------------------------------ only assigned PCs, Macs apart
MIXED = [HEAD, ["ZZ-PC-1", "CPU (ACER)", "05/01/2023"], ["ZZ-PC-2", "CPU (ACER)", "05/01/2023"], ["ZZ-PC-3", "CPU (HP)", "03/06/2025"],
         ["ZZ-MAC-1", "iMac 24-inch", "03/06/2025"], ["ZZ-AC-1", "FLOOR MOUNTED (4.0HP) DAIKIN", "02/10/2023"], ["ZZ-AC-2", "FLOOR MOUNTED (4.0HP) DAIKIN", "02/18/2025"]]


def test_only_a_status_is_chosen_on_the_edit_page(clean):
    _confirm(clean, _upload(clean, _xlsx(MIXED)))
    _place(clean)
    from services.lab_custodian import laboratories as labs
    pc = _asset("ZZ-PC-1")
    number, lab_id = pc.station_id, pc.station.lab_id
    url = f"/my/laboratories/stations/{number}"
    say = lambda page: clean.get(page).get_data(as_text=True)
    page = say(url)
    assert re.findall(r'<select[^>]* name="([^"]+)"', page) == [f"status_{key}" for key, _ in labs.components_of(pc.station.lab)]
    assert page.count('<option value="Working" selected>') == 15 and "Not Checked" not in page  # nothing to choose when all is well
    assert "Property Information" in page and "data-slot" not in page
    sent = lambda **more: _post(clean, url, version=re.search(r'name="version" value="([^"]*)"', say(url))[1], **more)
    refused = sent(status_monitor="Lost", status_mouse="Working")
    assert refused.status_code == 400 and "Choose one of the listed statuses for Monitor." in refused.get_data(as_text=True)
    assert sent(status_monitor="Missing", status_mouse="Working", system_unit="", keyboard="ZZ-PC-2").status_code == 302
    kept = _asset("ZZ-PC-1")
    assert (kept.station_id, kept.station_slot) == (number, "system_unit")  # no item is taken or put there by this page
    assert kept.station.details[labs.STATUS] == {"monitor": "Missing"}
    for shown in (f"{url}/view", f"/my/laboratories/{lab_id}"):
        assert "Incomplete" in say(shown) and "Missing" in say(shown), shown
    unsaid = sent(status_monitor="Not Working")
    assert unsaid.status_code == 400 and "State the issue of the Monitor." in unsaid.get_data(as_text=True)
    assert ("Monitor", "Missing") in labs.station_record(kept)["rows"]

    # several ticked PCs: one form, the PCs first
    other, many = _asset("ZZ-PC-2").station_id, f"/my/laboratories/{lab_id}/components"
    assert f'formaction="{many}"' in say(f"/my/laboratories/{lab_id}")
    form = say(f"{many}?pc={number}&pc={other}")
    assert re.findall(r'<h3 id="sec-[^"]+">([^<]+)</h3>', form) == ["Selected PCs (2)", "Components"] and "ZZ-PC-1" in form and "ZZ-PC-2" in form
    both = {"pc": [number, other]}
    for wrong, said in (({}, "Choose the status of at least one component."), ({"status_ups": "Lost"}, "listed statuses for UPS"),
                        ({"status_keyboard": "For Repair"}, "listed statuses for Keyboard"), ({"status_ups": "Not Working"}, "State the issue of the UPS.")):
        refused = _post(clean, many, **both, **wrong)
        assert refused.status_code == 400 and said in refused.get_data(as_text=True)
    assert _post(clean, many, **both, status_monitor="Working", status_cable_power="Missing", status_mouse="").status_code == 302
    assert [_asset(n).station.details[labs.STATUS] for n in ("ZZ-PC-1", "ZZ-PC-2")] == [{"cable_power": "Missing"}] * 2
    assert "Power Cable: Missing" in say(f"/my/laboratories/{lab_id}")
    assert _post(clean, many, **both, status_ups="Not Working", issue_ups="Battery does not charge").status_code == 302
    assert "Battery does not charge" in say(f"{url}/view")
    assert clean.get(many).status_code == 302  # none ticked


def test_a_pc_has_maintenance_only_while_it_is_in_a_laboratory(clean):
    from database.models import Laboratory, MaintenanceRecord, MaintenanceSchedule
    _confirm(clean, _upload(clean, _xlsx(MIXED)))
    assert {_on(n) for n in ("ZZ-PC-1", "ZZ-PC-3", "ZZ-MAC-1")} == {None}  # not assigned yet
    assert (_on("ZZ-AC-1"), _on("ZZ-AC-2")) == ("Air Conditioner", "Air Conditioner")
    assert "without a maintenance schedule" not in clean.get("/my/maintenance").get_data(as_text=True)
    pc, aircon = _asset("ZZ-PC-1").asset_id, _item("ZZ-AC-1").schedule_id
    refused = _post(clean, "/my/maintenance/assign", asset=pc, schedule=aircon, next_due="")
    assert refused.status_code == 400 and "must be assigned to a laboratory" in refused.get_data(as_text=True)

    _place(clean)
    assert _on("ZZ-PC-1") == _on("ZZ-PC-2") == "Windows PC" and _on("ZZ-PC-3") == "Windows PC"
    assert _on("ZZ-MAC-1") == "Mac PC"  # never with the common PCs
    view, edit = (clean.get(f"/my/it-assets/{pc}{page}").get_data(as_text=True) for page in ("", "/edit"))  # the buttons stay on Edit
    assert all(words in view and words in edit for words in ("View Laboratory", f"/my/maintenance/items/{pc}/history"))
    assert "No maintenance history yet" in clean.get(f"/my/maintenance/records?asset={pc}", follow_redirects=True).get_data(as_text=True)
    done = it_assets.today()
    _post(clean, "/my/maintenance/record", asset=pc, listed=pc, done_on=done.isoformat(), work_done="Cleaned", condition="Good")

    # Out of the laboratory: out of the maintenance, its record stays.
    lab = Laboratory.query.filter_by(name="ZZ Lab 1").one().lab_id
    assert _post(clean, f"/my/laboratories/{lab}/delete", "/my/maintenance/scheduling").status_code == 302
    assert {_on(n) for n in ("ZZ-PC-1", "ZZ-PC-2", "ZZ-PC-3", "ZZ-MAC-1")} == {None}
    assert {s.name for s in MaintenanceSchedule.query} == set(rules.DEFAULTS)
    assert MaintenanceRecord.query.filter_by(asset_id=pc).count() == 1
    page = clean.get(f"/my/it-assets/{pc}").get_data(as_text=True)
    assert "Maintenance History (1)" in page and "Set Schedule" not in page

    _place(clean)  # back in one: due again from its last maintenance
    assert _on("ZZ-PC-1") == "Windows PC" and _item("ZZ-PC-1").next_due == done + timedelta(weeks=1)
    assert _item("ZZ-PC-2").next_due == rules.next_due(date(2023, 5, 1), -1, done)


def test_a_restored_laboratory_brings_the_maintenance_of_its_pcs_back(clean):
    from database.models import DeletedRecord, Laboratory
    _confirm(clean, _upload(clean, _xlsx(MIXED)))
    _place(clean)
    lab = Laboratory.query.filter_by(name="ZZ Lab 1").one().lab_id
    _post(clean, f"/my/laboratories/{lab}/delete", "/my/maintenance/scheduling")
    assert _on("ZZ-PC-1") is None
    row = DeletedRecord.query.order_by(DeletedRecord.deleted_at.desc()).first()
    _post(clean, f"/my/archive/laboratories/{row.deleted_id}/restore")
    assert _on("ZZ-PC-1") == "Windows PC" and _on("ZZ-MAC-1") == "Mac PC"


def _before(rows):
    """The schedules as they were made before: [(name, interval, [Property Numbers])], all due in 3 days."""
    from database.connection import db
    from database.models import AssetMaintenance, MaintenanceSchedule
    for model in (AssetMaintenance, MaintenanceSchedule):
        db.session.query(model).delete()
    due = it_assets.today() + timedelta(days=3)
    for name, interval, numbers in rows:
        plan = MaintenanceSchedule(name=name, interval_months=interval)
        db.session.add(plan)
        db.session.flush()
        db.session.add_all([AssetMaintenance(asset_id=_asset(n).asset_id, schedule_id=plan.schedule_id, next_due=due) for n in numbers])
    db.session.commit()
    return due


def _rows(client):
    """What Scheduling shows: [(name, length, unit)]."""
    page = client.get("/my/maintenance/scheduling").get_data(as_text=True)
    body = page.split("data-scheduling")[1].split('class="serviceable-new"')[0]
    return list(zip(re.findall(r'name="name" value="([^"]+)"', body), re.findall(r'name="length"[^>]*? value="(\d*)"', body),
                    re.findall(r'<option value="(\w+)" selected', body)))


FIRST = [("Windows PC", "1", "weeks"), ("Mac PC", "1", "weeks"), ("Printer", "3", "months"), ("Air Conditioner", "6", "months")]


def test_the_schedules_made_before_become_one_for_each_equipment(clean):
    from database.connection import db
    from database.models import MaintenanceRecord, MaintenanceSchedule
    _confirm(clean, _upload(clean, _xlsx(MIXED)))
    _place(clean)
    _confirm(clean, _upload(clean, _xlsx([HEAD, ["ZZ-PC-9", "CPU (HP)", "03/06/2025"], ["ZZ-PJ-1", "Projector", "2023"]]), "more.xlsx"))
    due = _before([("PC Cleaning", -2, ["ZZ-PC-1", "ZZ-PC-2", "ZZ-MAC-1", "ZZ-PC-9"]), ("PC Cleaning – Mar 6, 2025", -2, ["ZZ-PC-3"]),
                   ("Air Conditioner Cleaning", 6, ["ZZ-AC-1", "ZZ-AC-2", "ZZ-PJ-1"])])
    aircon = _asset("ZZ-AC-1").asset_id
    _post(clean, "/my/maintenance/record", asset=aircon, listed=aircon, done_on=it_assets.today().isoformat(), work_done="Cleaned", condition="Good")
    after, kept = _item("ZZ-AC-1").next_due, _item("ZZ-PC-1").schedule_id

    rows = [("Windows PC", "2", "weeks"), ("Mac PC", "2", "weeks"), ("Printer", "3", "months"), ("Air Conditioner", "6", "months")]
    assert _rows(clean) == rows and _on("ZZ-PC-1") == "PC Cleaning"  # looking changes nothing
    assert "data-dirty-now" in clean.get("/my/maintenance/scheduling").get_data(as_text=True)
    assert _set(clean, *rows).status_code == 302
    assert {s.name for s in MaintenanceSchedule.query} == set(rules.DEFAULTS) and _rows(clean) == rows
    assert [_on(f"ZZ-{n}") for n in ("PC-1", "PC-2", "PC-3", "MAC-1", "AC-1", "PC-9", "PJ-1")] == ["Windows PC"] * 3 + ["Mac PC", "Air Conditioner", None, "Air Conditioner"]
    assert _item("ZZ-PC-1").schedule_id == kept and _item("ZZ-AC-1").next_due == after
    assert _item("ZZ-PC-1").next_due == _item("ZZ-PC-3").next_due == _item("ZZ-MAC-1").next_due == due
    assert MaintenanceRecord.query.filter_by(asset_id=aircon).count() == 1
    db.session.commit()
    assert "data-dirty-now" not in clean.get("/my/maintenance/scheduling").get_data(as_text=True)


def test_a_mac_is_never_among_the_windows_pcs_even_on_the_schedule_made_before(clean):
    _confirm(clean, _upload(clean, _xlsx(MIXED)))
    _place(clean)
    _before([("PC Cleaning", -1, ["ZZ-PC-1", "ZZ-PC-2", "ZZ-PC-3", "ZZ-MAC-1"]), ("Air Conditioner Cleaning", 6, ["ZZ-AC-1"])])

    def listed(kind):
        page = clean.get("/my/maintenance", query_string={"kind": kind}).get_data(as_text=True)
        return page, set(re.findall(r'class="asset-number">([^<]+)<', page))
    page, windows = listed("Windows PC")
    assert windows == {"ZZ-PC-1", "ZZ-PC-2", "ZZ-PC-3"} and listed("Mac PC")[1] == {"ZZ-MAC-1"} and listed("Air Conditioner")[1] == {"ZZ-AC-1"}
    assert 'value="Mac PC"' in page and _on("ZZ-MAC-1") == "PC Cleaning"  # nothing was saved
    for number, name in (("ZZ-MAC-1", "Mac PC"), ("ZZ-PC-1", "Windows PC")):
        asset = _asset(number).asset_id
        assert f">{name}</a>" in clean.get(f"/my/maintenance/items/{asset}").get_data(as_text=True)
        assert f"<p>{name} · Every week</p>" in clean.get(f"/my/maintenance/record?asset={asset}").get_data(as_text=True)
    assert clean.get("/my/maintenance/export?kind=Mac+PC").status_code == 200


def test_an_import_brings_the_schedules_made_before_up_to_date(clean):
    from database.models import MaintenanceSchedule
    _confirm(clean, _upload(clean, _xlsx(MIXED)))
    _place(clean)
    due = _before([("PC Cleaning", -1, ["ZZ-PC-1", "ZZ-MAC-1"])])
    _confirm(clean, _upload(clean, _xlsx([HEAD, ["ZZ-PR-9", "Printer (EPSON)", "02/10/2023"]]), "more.xlsx"))
    assert {s.name for s in MaintenanceSchedule.query} == set(rules.DEFAULTS)
    assert (_on("ZZ-PC-1"), _on("ZZ-MAC-1"), _on("ZZ-PR-9"), _on("ZZ-AC-1")) == ("Windows PC", "Mac PC", "Printer", "Air Conditioner") and _item("ZZ-MAC-1").next_due == due


# ------------------------------------------------------------------ the Scheduling page
@pytest.mark.parametrize("typed, name", [
    ("Aircon", "Air Conditioner"), ("aircons", "Air Conditioner"), ("printers", "Printer"), ("Computers", "Windows PC"), ("desktop", "Windows PC"), ("CPU", "Windows PC"), ("PC", "Windows PC"), ("Mac", "Mac PC"), ("windows computers", "Windows PC"), ("Mac PCs", "Mac PC"), ("iMac", "Mac PC"),
    ("Macs", "Mac PC"), ("PC Cleaning – Mar 6, 2025", "Windows PC"), ("Aircon Maintenance", "Air Conditioner"), ("water dispenser", "Water dispenser"), (" ", "")])
def test_a_name_means_its_equipment(typed, name):
    assert rules.named(typed) == name == rules.named(name)


def test_scheduling_aircon_puts_every_air_conditioner_on_it_when_imported(clean):
    from database.models import MaintenanceSchedule
    assert _rows(clean) == FIRST and MaintenanceSchedule.query.count() == 0
    _set(clean, *FIRST)
    _post(clean, "/my/maintenance/scheduling/delete", name="Air Conditioner")
    assert _rows(clean) == FIRST[:3]
    _confirm(clean, _upload(clean, _xlsx(FILE)))
    assert _item("ZZ-AC-1") is None and _on("ZZ-PR-1") == "Printer"  # deleted: it does not come back with an import
    assert "without a maintenance schedule" not in clean.get("/my/maintenance").get_data(as_text=True)

    saved = _set(clean, *FIRST[:3], new=("Aircon", "2", "months"), add="1")
    assert saved.status_code == 302 and _rows(clean)[3] == ("Air Conditioner", "2", "months")
    today = it_assets.today()
    assert _on("ZZ-AC-1") == "Air Conditioner" and _item("ZZ-AC-1").next_due == rules.next_due(date(2023, 2, 10), 2, today)  # there already
    _confirm(clean, _upload(clean, _xlsx([HEAD, ["ZZ-AC-2", "WALL MOUNTED AIRCON", "05/20/2024"]]), "more.xlsx"))
    assert _item("ZZ-AC-2").next_due == rules.next_due(date(2024, 5, 20), 2, today)
    _set(clean, *FIRST[:3], ("Air Conditioner", "3", "weeks"))
    assert _item("ZZ-AC-2").next_due == rules.next_due(date(2024, 5, 20), -3, today)


def test_a_word_of_its_own_and_what_a_person_chose(clean):
    chair = [["ZZ-WD-1", "Water Dispenser (HANABISHI)", "2024"], ["ZZ-WD-2", "Water dispensers, hot and cold", "2024"], ["ZZ-WD-3", "Table for water dispenser", "2024"]]
    _confirm(clean, _upload(clean, _xlsx([*FILE, *chair])))
    _place(clean)
    printer = _item("ZZ-PR-1").schedule_id
    _post(clean, "/my/maintenance/assign", asset=_asset("ZZ-WD-2").asset_id, schedule=printer, next_due="")
    _set(clean, *FIRST, new=("Water Dispenser", "4", "weeks"))
    assert _on("ZZ-WD-1") == "Water Dispenser" and _on("ZZ-WD-2") == "Printer"  # put there by a person,
    assert _item("ZZ-WD-2").next_due == rules.next_due(date(2024, 1, 1), 3, it_assets.today())  # and still due from its acquisition date
    _set(clean, *FIRST, new=("Projector", "1", "months"))
    assert [name for name, _, _ in _rows(clean)] == ["Windows PC", "Mac PC", "Printer", "Air Conditioner", "Projector", "Water Dispenser"]  # then by name
    assert _on("ZZ-PJ-1") == "Projector" and "Projector" in clean.get("/my/maintenance").get_data(as_text=True)

    # A closer word takes the items of the wider one, and gives them back when it is deleted.
    _set(clean, *FIRST, new=("Hot", "1", "months"))
    _set(clean, *FIRST, new=("Table", "1", "months"))
    assert (_on("ZZ-WD-3"), _on("ZZ-PT-1")) == ("Water Dispenser", "Table")
    _post(clean, "/my/maintenance/scheduling/delete", name="Water Dispenser")
    assert (_on("ZZ-WD-1"), _on("ZZ-WD-3")) == (None, "Table")
    _set(clean, *FIRST, new=("Water dispenser", "2", "months"))
    assert (_on("ZZ-WD-1"), _on("ZZ-WD-3")) == ("Water dispenser",) * 2
    _post(clean, "/my/maintenance/scheduling/delete", name="Projector")
    assert _on("ZZ-PJ-1") is None


def test_scheduling_refuses_what_is_not_right_and_keeps_what_was_typed(clean):
    from database.models import MaintenanceSchedule
    _set(clean, *FIRST)
    for rows, new, problem in (([("Windows PC", "0", "weeks")], ("", "", "months"), "Enter 1 to 60."), ([("Windows PC", "61", "weeks")], ("", "", "months"), "Enter 1 to 60."),
                               ([], ("aircon", "2", "months"), "Air Conditioner is already in the list."), ([], ("", "2", "months"), "Enter the name."),
                               ([], ("Projector", "", "months"), "Enter 1 to 60."), ([], ("<b>", "2", "months"), "Use letters and numbers")):
        sent = _set(clean, *rows, new=new)
        assert sent.status_code == 400 and problem in sent.get_data(as_text=True), problem
    assert _rows(clean) == FIRST and MaintenanceSchedule.query.count() == 4
    assert _set(clean, *FIRST, add="1").status_code == 400
    assert _set(clean, ("Windows PC", "2", "weeks"), add="1").status_code == 302 and _rows(clean)[0] == ("Windows PC", "2", "weeks")
    for name in ("Windows PC", "Mac PC", "Printer", "Air Conditioner"):
        _post(clean, "/my/maintenance/scheduling/delete", name=name)
    assert _rows(clean) == [] and _post(clean, "/my/maintenance/scheduling/delete", name="Windows PC").status_code == 302  # none is a choice too
    for old in ("/my/maintenance/new", "/my/maintenance/5/edit"):
        assert clean.get(old).location.endswith("/my/maintenance/scheduling")


def test_the_names_pc_and_mac_become_windows_pc_and_mac_pc(clean):
    from database.models import MaintenanceSchedule
    _confirm(clean, _upload(clean, _xlsx(MIXED)))
    _place(clean)
    due = _before([("PC", -2, ["ZZ-PC-1", "ZZ-PC-2"]), ("Mac", -1, ["ZZ-MAC-1"]), ("Air Conditioner", 6, ["ZZ-AC-1"])])
    page = clean.get("/my/maintenance").get_data(as_text=True)
    assert 'value="Windows PC"' in page and 'value="Mac PC"' in page and 'value="PC"' not in page  # named so at once
    assert f"<dd><a href=\"/my/maintenance?schedule={_item('ZZ-PC-1').schedule_id}\">Windows PC</a>" in clean.get(f"/my/maintenance/items/{_asset('ZZ-PC-1').asset_id}").get_data(as_text=True)
    rows = [("Windows PC", "2", "weeks"), ("Mac PC", "1", "weeks"), ("Air Conditioner", "6", "months")]  # a deleted Printer stays deleted
    assert _rows(clean) == rows and "data-dirty-now" in clean.get("/my/maintenance/scheduling").get_data(as_text=True)
    _set(clean, *rows)
    assert {s.name for s in MaintenanceSchedule.query} == {name for name, _, _ in rows} and _rows(clean) == rows
    assert (_on("ZZ-PC-1"), _on("ZZ-MAC-1")) == ("Windows PC", "Mac PC") and _item("ZZ-PC-1").next_due == _item("ZZ-MAC-1").next_due == due
    listed = clean.get("/my/it-assets").get_data(as_text=True)
    assert listed.count('data-fact-type="Windows PC"') == 3 and listed.count('data-fact-type="Mac PC"') == 1 and 'data-fact-type="PC"' not in listed
