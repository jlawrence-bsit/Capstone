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


def _post(client, url, page="/my/maintenance/new", **data):
    token = re.search(r'name="csrf_token" value="([^"]+)"', client.get(page).get_data(as_text=True))[1]
    return client.post(url, data={"csrf_token": token, **data})


def test_an_import_schedules_its_pcs_printers_and_air_conditioners(clean):
    _confirm(clean, _upload(clean, _xlsx(FILE)))
    pc, aircon, today = _item("ZZ-PC-1"), _item("ZZ-AC-1"), it_assets.today()
    assert (pc.schedule.name, asset_maintenance.every(pc.schedule.interval_months)) == ("PC Cleaning", "Every week")
    assert (aircon.schedule.name, asset_maintenance.every(aircon.schedule.interval_months)) == ("Air Conditioner Cleaning", "Every 6 months")
    assert pc.next_due == rules.next_due(date(2023, 5, 1), -1, today) and aircon.next_due == rules.next_due(date(2023, 2, 10), 6, today)
    printer = _item("ZZ-PR-1")
    assert (printer.schedule.name, asset_maintenance.every(printer.schedule.interval_months)) == ("Printer Cleaning", "Every 3 months")
    assert printer.next_due == rules.next_due(date(2023, 2, 10), 3, today)
    assert _item("ZZ-PJ-1") is None and _item("ZZ-PT-1") is None  # a projector, and a table for a printer
    page = clean.get("/my/maintenance").get_data(as_text=True)
    assert "PC Cleaning" in page and "Printer Cleaning" in page and "Air Conditioner Cleaning" in page and "without a cleaning schedule" not in page


def test_a_printer_is_found_by_its_model_or_by_another_column_of_the_file(clean):
    rows = [["Property No.", "Description", "Item", "Brand", "Date Acquired"],
            ["ZZ-1", "EPSON L3210", "", "", "2023"], ["ZZ-2", "L5290 black", "", "Epson", "2023"], ["ZZ-3", "Color, A4, wireless", "Printer", "HP", "2023"],
            ["ZZ-4", "EPSON EB-X06", "Projector", "Epson", "2023"], ["ZZ-5", "EPSON 003 ink bottle", "Printer supplies", "Epson", "2023"],
            ["ZZ-6", "EPSON black", "Projector", "", "2023"], ["ZZ-7", "Plastic chair", "Furniture", "", "2023"]]
    _confirm(clean, _upload(clean, _xlsx(rows)))
    found = {n: _item(f"ZZ-{n}") for n in range(1, 8)}
    assert [n for n, item in found.items() if item] == [1, 2, 3]
    assert {item.schedule.name for item in found.values() if item} == {"Printer Cleaning"}
    page = clean.get("/my/it-assets").get_data(as_text=True)
    assert page.count('data-fact-type="Printer"') == 3 and page.count('data-fact-type="Projector"') == 2


def test_past_dates_are_shown_but_never_saved_as_done(clean):
    from database.models import MaintenanceRecord
    _confirm(clean, _upload(clean, _xlsx(FILE)))
    aircon = _asset("ZZ-AC-1")
    past = rules.dates_before(date(2023, 2, 10), 6, it_assets.today())
    assert MaintenanceRecord.query.filter_by(asset_id=aircon.asset_id).count() == 0
    url = f"/my/maintenance/items/{aircon.asset_id}/dates"
    assert clean.get(url).get_data(as_text=True).count("No Record") == len(past)
    assert f"{len(past)} without a record" in clean.get(f"/my/it-assets/{aircon.asset_id}").get_data(as_text=True)
    done = it_assets.today()
    sent = _post(clean, "/my/maintenance/record", asset=aircon.asset_id, listed=aircon.asset_id, done_on=done.isoformat(), work_done="Cleaned", condition="Good")
    assert sent.status_code == 302 and _item("ZZ-AC-1").next_due == asset_maintenance.add_months(done, 6)
    page = clean.get(url).get_data(as_text=True)
    assert page.count("No Record") == len(past) and page.count(">Done<") == 1


def test_a_person_can_change_everything_and_an_import_keeps_it(clean):
    _confirm(clean, _upload(clean, _xlsx(FILE)))
    schedule, pc = _item("ZZ-PC-1").schedule_id, _asset("ZZ-PC-1").asset_id
    _post(clean, f"/my/maintenance/{schedule}/edit", name="Computers", length="2", unit="weeks", next_due="", had=pc, asset=pc)
    item = _item("ZZ-PC-1")
    assert (item.schedule.name, item.schedule.interval_months) == ("Computers", -2)
    assert item.next_due == rules.next_due(date(2023, 5, 1), -2, it_assets.today())  # counted again

    more = [HEAD, ["ZZ-PC-1", "CPU (ACER)", "05/01/2023"], ["ZZ-PC-2", "CPU (HP)", "2024"]]
    _confirm(clean, _upload(clean, _xlsx(more)))
    second = _item("ZZ-PC-2").schedule
    assert _item("ZZ-PC-1").schedule_id == schedule and second.schedule_id != schedule  # the new PC has a record of its own,
    assert (second.name, second.interval_months) == ("Computers 2", -2)  # with the name and the interval that a person gave the first
    assert _item("ZZ-PC-2").next_due == rules.next_due(date(2024, 1, 1), -2, it_assets.today())  # only the year is known

    _post(clean, "/my/maintenance/assign", asset=pc, schedule="none", next_due="")
    _confirm(clean, _upload(clean, _xlsx(more), "again.xlsx"))
    assert _item("ZZ-PC-1") is None and _item("ZZ-PC-2") is not None  # taken off: stays off


def test_items_of_another_schedule_are_not_listed_to_choose_from(clean):
    _confirm(clean, _upload(clean, _xlsx(FILE)))
    pcs, aircons = _item("ZZ-PC-1").schedule_id, _item("ZZ-AC-1").schedule_id

    def listed(url):
        return set(re.findall(r'class="asset-number">([^<]+)<', clean.get(url).get_data(as_text=True)))
    assert listed(f"/my/maintenance/{pcs}/edit") == {"ZZ-PC-1", "ZZ-PJ-1", "ZZ-PT-1"}
    assert listed(f"/my/maintenance/{aircons}/edit") == {"ZZ-AC-1", "ZZ-PJ-1", "ZZ-PT-1"}
    assert listed("/my/maintenance/new") == {"ZZ-PJ-1", "ZZ-PT-1"}
    _post(clean, "/my/maintenance/assign", asset=[_asset("ZZ-PJ-1").asset_id, _asset("ZZ-PT-1").asset_id], schedule=pcs, next_due="")
    page = clean.get("/my/maintenance/new").get_data(as_text=True)
    assert "Every item already has a schedule" in page and "No Equipment Records Found" not in page
    assert _item("ZZ-AC-1").schedule_id == aircons


def test_the_remaining_days_have_their_own_row(clean):
    _confirm(clean, _upload(clean, _xlsx(FILE)))
    pc, schedule, today = _asset("ZZ-PC-1").asset_id, _item("ZZ-PC-1").schedule_id, it_assets.today()
    for days, text in ((1, "1 day"), (200, "200 days"), (0, "Due today"), (-5, "5 days overdue")):
        due = today + timedelta(days=days)
        _post(clean, "/my/maintenance/assign", asset=pc, schedule=schedule, next_due=due.isoformat())
        for url in (f"/my/it-assets/{pc}", f"/my/maintenance/items/{pc}/dates", f"/my/maintenance/{schedule}"):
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
    db.session.query(ItAssetImport).update({"report": "not readable"})
    db.session.commit()
    page = clean.get(f"/my/it-assets/{_asset('ZZ-PC-1').asset_id}")
    assert page.status_code == 200 and "without a record" in page.get_data(as_text=True)


def test_items_are_recorded_one_at_a_time_each_with_its_condition(clean):
    from database.models import MaintenanceRecord
    more = [HEAD, ["ZZ-PC-1", "CPU (ACER)", "05/01/2023"], ["ZZ-PC-2", "CPU (HP)", "05/01/2023"], ["ZZ-PC-3", "CPU (HP)", "05/01/2023"]]
    _confirm(clean, _upload(clean, _xlsx(more)))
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


def test_the_condition_after_is_required_and_the_field_shows_the_present_one(clean):
    from database.connection import db
    from database.models import MaintenanceRecord
    _confirm(clean, _upload(clean, _xlsx([HEAD, ["ZZ-PC-1", "CPU (ACER)", "05/01/2023"]])))
    pc = _asset("ZZ-PC-1").asset_id
    field = lambda: re.search(r'<input[^>]* name="condition"[^>]*>', clean.get(f"/my/maintenance/record?asset={pc}").get_data(as_text=True))[0]
    assert " required" in field() and 'placeholder="Enter the condition"' in field()  # it has none yet
    _asset("ZZ-PC-1").condition = "GC"
    db.session.commit()
    assert 'placeholder="GC"' in field() and 'value=""' in field()
    sent = {"asset": pc, "listed": pc, "done_on": it_assets.today().isoformat(), "work_done": "Cleaned"}
    refused = _post(clean, "/my/maintenance/record", **sent)
    assert refused.status_code == 400 and "Enter the condition after the maintenance." in refused.get_data(as_text=True)
    assert _post(clean, "/my/maintenance/record", **sent, condition="gc", remarks="Fan replaced").status_code == 302
    assert (MaintenanceRecord.query.filter_by(asset_id=pc).one().condition, _asset("ZZ-PC-1").condition) == ("GC", "GC")
    latest = clean.get(f"/my/it-assets/{pc}").get_data(as_text=True).split(">Latest Maintenance<")[1]
    assert re.search(r"<dt>Remarks</dt><dd>\s*Fan replaced", latest)
    record = MaintenanceRecord.query.filter_by(asset_id=pc).one()
    for page in (latest, clean.get(f"/my/maintenance/records/{record.record_id}").get_data(as_text=True).split(">Work</h4>")[1]):
        assert re.findall(r"<dt>([^<]+)</dt>", page)[:5] == ["Date Done", "Performed By", "Condition", "Work Done", "Remarks"]


def test_items_are_always_listed_laboratory_by_laboratory(clean):
    from database.connection import db
    from database.models import ItAsset, LabStation, Laboratory
    pcs = [[f"ZZ-PC-{n}", "CPU (ACER)", f"05/0{n}/2023"] for n in range(1, 7)]
    _confirm(clean, _upload(clean, _xlsx([HEAD, *pcs])))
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
    for url in (f"/my/maintenance/{plan}", f"/my/maintenance/record?plan={plan}&whole=1", f"/my/maintenance/record?{everything}",
                f"/my/maintenance/{plan}/edit"):
        found = re.findall(r'class="asset-number">ZZ-PC-(\d)<', clean.get(url).get_data(as_text=True))
        assert found == ["4", "2", "3", "1", "6", "5"], url


def test_work_to_do_is_shown_nowhere_and_work_done_is_left_to_the_user(clean):
    _confirm(clean, _upload(clean, _xlsx(FILE)))
    schedule, pc = _item("ZZ-PC-1").schedule_id, _asset("ZZ-PC-1").asset_id
    _post(clean, f"/my/maintenance/{schedule}/edit", name="Computers", length="1", unit="weeks", next_due="", had=pc, asset=pc)
    for url in ("/my/maintenance", "/my/maintenance/new", f"/my/maintenance/{schedule}", f"/my/maintenance/{schedule}/edit"):
        assert "work to do" not in clean.get(url).get_data(as_text=True).lower(), url
    _item("ZZ-PC-1").schedule.tasks = "Clean the system unit"  # saved with the schedules made before
    for url in (f"/my/maintenance/record?asset={pc}", f"/my/maintenance/record?plan={schedule}&whole=1"):
        field = re.search(r'<textarea id="mt-work"([^>]*)>(.*?)</textarea>', clean.get(url).get_data(as_text=True), re.S)
        assert " required" in field[1] and field[2] == "", url


def test_a_new_file_adds_records_for_new_items_and_keeps_those_of_existing_ones(clean):
    from database.models import MaintenanceRecord, MaintenanceSchedule
    _confirm(clean, _upload(clean, _xlsx([HEAD, ["ZZ-PC-1", "CPU (ACER)", "05/01/2023"], ["ZZ-PC-2", "CPU (ACER)", "05/01/2023"]])))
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
    assert kept() == before and past() == dates
    record = MaintenanceRecord.query.filter_by(asset_id=one).one()
    assert (record.done_on, record.condition, before[0][3]) == (done, "Good", done + timedelta(weeks=1))
    new = _item("ZZ-PC-3")
    assert new.schedule.name == "PC Cleaning 2" and _item("ZZ-PC-4").schedule_id == new.schedule_id != before[0][0]
    today = it_assets.today()
    assert (new.next_due, _item("ZZ-PC-4").next_due) == tuple(rules.next_due(date(2024, 6, d), -1, today) for d in (14, 17))

    # The same file again: nothing is new. A third one with a new PC: a third record.
    _confirm(clean, _upload(clean, _xlsx(more), "second-again.xlsx"))
    assert kept() == before and MaintenanceSchedule.query.count() == 2
    _confirm(clean, _upload(clean, _xlsx(more + [["ZZ-PC-5", "CPU (HP)", "01/05/2025"]]), "third.xlsx"))
    assert _item("ZZ-PC-5").schedule.name == "PC Cleaning 3" and kept() == before and MaintenanceSchedule.query.count() == 3


def test_a_date_chosen_by_a_person_stays_when_the_interval_changes(clean):
    _confirm(clean, _upload(clean, _xlsx(FILE)))
    schedule, pc = _item("ZZ-PC-1").schedule_id, _asset("ZZ-PC-1").asset_id
    chosen = rules.next_due(date(2023, 5, 1), -1, it_assets.today()) + timedelta(days=3)
    _post(clean, "/my/maintenance/assign", asset=pc, schedule=schedule, next_due=chosen.isoformat())
    _post(clean, f"/my/maintenance/{schedule}/edit", name="PC Cleaning", length="1", unit="months", next_due="", had=pc, asset=pc)
    assert _item("ZZ-PC-1").next_due == chosen


def test_assets_imported_before_get_theirs_with_one_button(clean):
    from database.connection import db
    from database.models import AssetMaintenance, MaintenanceSchedule
    _confirm(clean, _upload(clean, _xlsx(FILE)))
    for model in (AssetMaintenance, MaintenanceSchedule):
        db.session.query(model).delete()
    db.session.commit()
    page = clean.get("/my/maintenance").get_data(as_text=True)
    assert "<strong>1 PC</strong>, <strong>1 printer</strong> and <strong>1 air conditioner</strong> without" in page
    assert _post(clean, "/my/maintenance/set-up").status_code == 302
    assert _item("ZZ-PC-1").next_due == rules.next_due(date(2023, 5, 1), -1, it_assets.today()) and _item("ZZ-AC-1") is not None and _item("ZZ-PR-1") is not None
    assert "without a cleaning schedule" not in clean.get("/my/maintenance").get_data(as_text=True)
