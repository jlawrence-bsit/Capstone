"""Laboratories with their own station columns: the columns typed in the form, the headings of an imported file, the
kind of equipment each column takes, and the import from a laboratory's own page.

The page tests run against the configured database but leave nothing in it: commit only flushes, so each request's
transaction is rolled back, and audit entries written on their own are captured."""

import io
import re
from types import SimpleNamespace

import pytest

from clients import app, audit_entries, client_for, no_access_denied_rows  # noqa: F401 - fixtures
from services import laboratories as rules


def _asset(description, slot=None, number="P-1"):
    return SimpleNamespace(description=description, station_slot=slot, property_number=number, asset_id=1)


def _lab(columns=(), stations=()):
    return SimpleNamespace(station_columns=list(columns), stations=list(stations), name="Lab 1")


# ------------------------------------------------------------------ the columns of a laboratory
def test_a_laboratory_without_columns_has_the_usual_five():
    assert rules.columns_of(_lab()) == list(rules.SLOTS)
    assert rules.saved_columns(rules.SLOTS) == []  # kept as [] in the database


def test_columns_typed_keep_their_kind_and_new_ones_get_their_own_key():
    columns, problems = rules.columns_from_text("CPU, Monitor, UPS / AVR, Headset, Web Camera")
    assert problems == []
    assert columns == [("system_unit", "CPU"), ("monitor", "Monitor"), ("ups", "UPS / AVR"),
                       ("c_headset", "Headset"), ("c_web_camera", "Web Camera")]
    assert all(re.fullmatch(r"[a-z0-9_]{1,20}", key) for key, _ in columns)  # what the database check allows
    assert rules.columns_from_text("")[1] == ["Enter at least one station column."]
    assert any("once" in p for p in rules.columns_from_text("Monitor, monitor")[1])
    assert any("at most" in p for p in rules.columns_from_text(", ".join(f"C{n}" for n in range(25)))[1])


def test_a_column_with_items_cannot_be_removed():
    station = SimpleNamespace(name="PC-01", assets=[_asset("HEADSET (A4TECH)", "c_headset")])
    lab = _lab([{"key": "monitor", "label": "Monitor"}, {"key": "c_headset", "label": "Headset"}], [station])
    columns, problems = rules.columns_from_text("Monitor", lab)
    assert problems and "Headset has items at 1 station" in problems[0]
    columns, problems = rules.columns_from_text("Headset, LCD Monitor, Monitor", lab)
    assert problems == [] and columns[0] == ("c_headset", "Headset") and ("monitor", "Monitor") in columns
    assert columns[1][0] not in ("monitor", "c_headset")  # a new column, its own key


def test_new_keys_never_clash():
    taken = {"c_headset"}
    key = rules.new_key("Headset", taken)
    assert key != "c_headset" and key.startswith("c_headset") and len(key) <= 20
    long = rules.new_key("A very long heading of a column that goes on", set())
    assert len(long) <= 20 and long.startswith("c_")


# ------------------------------------------------------------------ what goes in a column
def test_the_usual_kinds_stay_in_their_own_columns_and_others_take_the_rest():
    cpu, headset = _asset("CPU (COOLER MASTER) MODEL X"), _asset("HEADSET (A4TECH) MODEL HS-7P")
    assert rules.fits(cpu, "system_unit") and not rules.fits(cpu, "c_headset")
    assert rules.fits(headset, "c_headset") and not rules.fits(headset, "monitor")
    columns = [("system_unit", "System Unit"), ("c_headset", "Headset")]
    assert rules.slot_in(headset, columns) == "c_headset" and rules.slot_in(cpu, columns) == "system_unit"
    assert rules.slot_in(_asset("MONITOR (ACER)"), columns) is None  # this laboratory has no Monitor column
    assert rules.slot_in(_asset("AIRCON (CARRIER)"), columns) is None  # room equipment


# ------------------------------------------------------------------ the headings of a file
def test_any_heading_is_an_equipment_column():
    mapping = rules.file_mapping(["No.", "PC No.", "CPU", "Monitor", "Headset", "Webcam", "Condition", "Remarks"])
    assert mapping["station"] == 1 and mapping["condition"] == 6 and "lab" not in mapping
    assert mapping["equipment"] == [(2, "CPU"), (3, "Monitor"), (4, "Headset"), (5, "Webcam"), (7, "Remarks")]


def test_a_text_column_is_kept_with_its_kind():
    columns = [("c_property_number", "PROPERTY NUMBER"), ("c_clean", "CLEAN"), ("monitor", "Monitor")]
    saved = rules.saved_columns(columns, {"c_property_number", "c_clean"})
    assert saved[0] == {"key": "c_property_number", "label": "PROPERTY NUMBER", "kind": "text"}
    assert saved[2] == {"key": "monitor", "label": "Monitor"}
    lab = _lab(saved)
    assert rules.text_columns(lab) == {"c_property_number", "c_clean"}
    assert rules.item_columns(lab) == [("monitor", "Monitor")]
    assert rules.new_key("Monitor", set(), usual=False) == "c_monitor"  # a text column never takes a usual key
    assert rules.saved_columns(rules.SLOTS) == []
    with_head = rules.saved_columns(rules.SLOTS, station="PC #")
    assert with_head == [{"key": "station", "label": "PC #", "kind": "station"}]
    assert rules.station_label(_lab(with_head)) == "PC #" and rules.columns_of(_lab(with_head)) == list(rules.SLOTS)
    assert rules.station_label(_lab()) == "Station"


def test_the_usual_columns_with_nothing_at_them_give_way_to_the_files():
    assert rules._start_columns(_lab()) == ([], set())
    at = SimpleNamespace(assets=[_asset("MONITOR (ACER)", "monitor")])
    assert rules._start_columns(_lab(stations=[at]))[0] == list(rules.SLOTS)
    own = [{"key": "c_clean", "label": "CLEAN", "kind": "text"}]
    assert rules._start_columns(_lab(own)) == ([("c_clean", "CLEAN")], {"c_clean"})


def test_a_files_own_columns_and_values_are_shown(app, audit_entries):
    """A maintenance checklist (PC #, then PROPERTY NUMBER, CLEAN, ... with no Property Number of the inventory): the
    laboratory takes its columns, in order, and each station keeps what the file says. An empty column is left out."""
    from database.connection import db
    from database.models import Laboratory
    from services import it_assets
    rows = [["", "PC #", "PROPERTY NUMBER", "CLEAN", "RESET", "ISSUES"],
            [None, 1, "ZZ-SERIAL-0001", "YES", None, "NO ISSUE"],
            [None, 2, "ZZ-SERIAL-0002", "YES", None, "MISSING 1 RAM"]]
    table = it_assets.read_file("lab.xlsx", _xlsx(rows))
    with app.test_request_context():
        try:
            plan = rules.plan_import(table, rules.file_mapping(table["headers"]), None,
                                     {"name": "ZZ File Lab", "room": "", "building": ""})
            assert not plan.errors, plan.errors
            rules.apply_import(plan, SimpleNamespace(id=None))
            lab = Laboratory.query.filter_by(name="ZZ File Lab").one()
            assert rules.columns_of(lab) == [("c_property_number", "PROPERTY NUMBER"), ("c_clean", "CLEAN"),
                                             ("c_issues", "ISSUES")]
            assert rules.text_columns(lab) == {"c_property_number", "c_clean", "c_issues"}
            assert rules.item_columns(lab) == []
            assert rules.station_label(lab) == "PC #"  # the file's own heading, not Station
            second = next(s for s in lab.stations if s.name == "2")
            assert rules.detail_of(second, "c_issues") == "MISSING 1 RAM"
            assert rules.detail_of(second, "c_property_number") == "ZZ-SERIAL-0002"
            # the same file again: nothing to change
            again = rules.plan_import(table, rules.file_mapping(table["headers"]), lab)
            assert not again.errors and not again.entries and again.unchanged == 2
            # a station's text value is changed on its page, and logged
            values = {"name": "2", "c_property_number": "ZZ-SERIAL-0002", "c_clean": "NO", "c_issues": ""}
            assert rules.station_problems(values, second)[0] == []
            assert rules.apply_station(second, values, {}, SimpleNamespace(id=None)) == 2
            assert second.details == {"c_property_number": "ZZ-SERIAL-0002", "c_clean": "NO"}
        finally:
            db.session.rollback()


def test_each_laboratory_is_a_sheet_of_its_own():
    from services import sheets
    from openpyxl import load_workbook
    used = set()
    assert [sheets.sheet_title(n, used) for n in ("Lab 1", "lab 1", "A/B: [x]?", "L" * 40)] == \
        ["Lab 1", "lab 1 (2)", "A B   x", "L" * 31]
    body = sheets.workbook_of([("Lab 1", [sheets.Column("station", "PC #")], [{"station": "1"}], ["Lab 1", "Room: 202"]),
                               ("Lab 2", [sheets.Column("station", "PC #")], [])])
    book = load_workbook(io.BytesIO(body))
    assert book.sheetnames == ["Lab 1", "Lab 2"]
    # Its name and room on top, a blank row, then the table.
    first = book["Lab 1"]
    assert [first[f"A{n}"].value for n in range(1, 5)] == ["Lab 1", "Room: 202", None, "PC #"] and first["A5"].value == "1"
    assert book["Lab 2"]["A1"].value == "PC #"  # no lines on top: the table starts at the top


# ------------------------------------------------------------------ the import from a laboratory's page
def _xlsx(rows):
    from openpyxl import Workbook
    book = Workbook()
    for row in rows:
        book.active.append(row)
    data = io.BytesIO()
    book.save(data)
    return data.getvalue()


@pytest.fixture
def custodian(app, monkeypatch):
    from database.connection import db
    monkeypatch.setattr(db.session, "commit", db.session.flush)  # each request is rolled back at its end
    monkeypatch.setattr(rules, "keep_lab_file", lambda *args: None)  # no copy of a test file is kept
    return client_for(app, "Laboratory Custodian")


def test_the_laboratory_page_has_no_import_or_add_station(app, custodian):
    """A laboratory's stations come from its file, chosen in Edit Laboratory: its page has no Import or Add Station,
    and their pages are gone."""
    from database.models import Laboratory
    with app.app_context():
        lab = Laboratory.query.order_by(Laboratory.lab_id).first()
        if lab is None:
            pytest.skip("no laboratory in the database")
        lab_id = lab.lab_id
    html = custodian.get(f"/my/laboratories/{lab_id}").get_data(as_text=True)
    assert "data-asset-upload" not in html and "Add Station" not in html
    assert custodian.get(f"/my/laboratories/{lab_id}/stations/new").status_code == 404
    assert custodian.post(f"/my/laboratories/{lab_id}/import").status_code in (400, 404)
    listing = custodian.get("/my/laboratories").get_data(as_text=True)
    assert "data-asset-upload" not in listing and "Add Laboratory" in listing and "Export" in listing


def test_a_laboratory_is_added_with_its_stations_read_from_a_file(app, custodian, audit_entries):
    """Add Laboratory with Import: one station per PC row, saved at once with Confirm Import."""
    from database.models import Laboratory
    form = custodian.get("/my/laboratories/new").get_data(as_text=True)
    assert 'name="file"' in form and 'name="stations"' not in form and 'name="columns"' not in form
    token = re.search(r'name="csrf_token" value="([^"]+)"', form).group(1)
    rows = [["PC No.", "Monitor", "Headset"], ["PC-01", "", ""], ["PC-02", "", ""], ["PC-03", "", "NOT-AN-ASSET-9"]]
    response = custodian.post("/my/laboratories/new", data={
        "csrf_token": token, "name": "ZZ Test Lab", "room": "301", "building": "Annex", "file": (io.BytesIO(_xlsx(rows)), "lab.xlsx")},
        content_type="multipart/form-data")
    # Confirm Import: saved at once (the file's contents were shown on the form), then the new laboratory's page
    assert response.status_code == 302 and re.search(r"/laboratories/\d+$", response.headers["Location"])
    with app.app_context():  # rolled back: nothing kept
        assert Laboratory.query.filter_by(name="ZZ Test Lab").count() == 0
    # a file without a Station column changes nothing and says why
    response = custodian.post("/my/laboratories/new", data={
        "csrf_token": token, "name": "ZZ Test Lab", "file": (io.BytesIO(_xlsx([["Monitor"], ["X"]])), "lab.xlsx")},
        content_type="multipart/form-data")
    assert response.status_code == 400 and "Nothing was saved" in response.get_data(as_text=True)
    # without a file: the laboratory alone; the name is still checked first
    response = custodian.post("/my/laboratories/new", data={"csrf_token": token, "name": "", "room": ""})
    assert response.status_code == 400


def test_the_number_of_stations_is_counted_from_the_file(custodian):
    form = custodian.get("/my/laboratories/new").get_data(as_text=True)
    assert "Number of Stations" not in form and 'name="room"' in form and 'name="building"' in form
    assert "data-count-url" in form  # the stations are counted from the chosen file
    token = re.search(r'name="csrf_token" value="([^"]+)"', form).group(1)

    def count(rows):
        return custodian.post("/my/laboratories/new/count", data={
            "csrf_token": token, "file": (io.BytesIO(_xlsx(rows)), "lab.xlsx")}, content_type="multipart/form-data")

    rows = [["PC No.", "Monitor"], ["PC-01", ""], ["PC-02", ""], ["", ""], ["pc-02", ""], ["PC-03", ""]]
    assert count(rows).get_json()["stations"] == 3  # blank rows and a name twice count once
    response = count([["Monitor"], ["X"]])
    assert response.status_code == 400 and "PC Number column" in response.get_json()["error"]


def test_a_chosen_file_is_read_and_shown_at_once(custodian):
    form = custodian.get("/my/laboratories/new").get_data(as_text=True)
    assert "data-lab-preview" in form and "one row per PC" not in form
    token = re.search(r'name="csrf_token" value="([^"]+)"', form).group(1)
    rows = [["", "PC #", "Issues"], [None, "1", "NO ISSUE"], [None, "2", "MISSING 1 RAM"]]
    result = custodian.post("/my/laboratories/new/count", data={
        "csrf_token": token, "file": (io.BytesIO(_xlsx(rows)), "lab.xlsx")}, content_type="multipart/form-data").get_json()
    assert result["stations"] == 2 and result["total"] == 2
    assert result["headers"] == ["PC #", "Issues"]  # the empty column is left out
    assert result["rows"] == [["1", "NO ISSUE"], ["2", "MISSING 1 RAM"]]


def test_the_edit_page_shows_the_records_under_the_file_field(app, custodian, audit_entries):
    """Edit Laboratory: no Station Columns field; the stations file field, with the laboratory's records under it. A
    chosen file is imported into the laboratory on save; one that cannot be imported changes nothing."""
    from database.models import Laboratory
    with app.app_context():
        lab = Laboratory.query.order_by(Laboratory.lab_id).first()
        if lab is None:
            pytest.skip("no laboratory in the database")
        lab_id, name, count = lab.lab_id, lab.name, len(lab.stations)
    form = custodian.get(f"/my/laboratories/{lab_id}/edit").get_data(as_text=True)
    assert 'name="columns"' not in form and "Station Columns" not in form
    assert 'name="file"' in form and "data-lab-current" in form
    assert form.index('name="file"') < form.index("data-lab-current")
    assert form.count("<tr>") >= count + 1 if count else "No stations yet" in form
    token = re.search(r'name="csrf_token" value="([^"]+)"', form).group(1)
    version = re.search(r'name="version" value="([^"]*)"', form).group(1)
    base = {"csrf_token": token, "version": version, "name": name, "room": "", "building": ""}
    rows = [["PC #", "CLEAN"], ["ZZ-EDIT-1", "YES"]]
    done = custodian.post(f"/my/laboratories/{lab_id}/edit", data={**base, "file": (io.BytesIO(_xlsx(rows)), "lab.xlsx")},
                          content_type="multipart/form-data")
    assert done.status_code == 302 and done.headers["Location"].endswith(f"/laboratories/{lab_id}")
    bad = custodian.post(f"/my/laboratories/{lab_id}/edit", data={**base, "file": (io.BytesIO(_xlsx([["CLEAN"], ["YES"]])), "lab.xlsx")},
                         content_type="multipart/form-data")
    assert bad.status_code == 400 and "Nothing was saved" in bad.get_data(as_text=True)
    with app.app_context():  # rolled back: nothing kept
        from database.models import LabStation
        assert LabStation.query.filter_by(name="ZZ-EDIT-1").count() == 0


def test_the_pc_number_and_property_number_cannot_be_edited(app, custodian, audit_entries):
    """A station's page: its PC Number and Property Number are shown read-only and kept even if changed in the
    request; the other values are saved. No Station History on the page (the changes are in the activity logs)."""
    from database.models import LabStation, Laboratory
    with app.app_context():
        lab = next((x for x in Laboratory.query.all() if rules.locked_columns(x)), None)
        if lab is None or not lab.stations:
            pytest.skip("no laboratory with a Property Number column")
        station = lab.stations[0]
        sid, name, key = station.station_id, station.name, next(iter(rules.locked_columns(lab)))
        number = rules.detail_of(station, key)
        other = next((k for k in rules.text_columns(lab) if k != key), None)
    page = custodian.get(f"/my/laboratories/stations/{sid}").get_data(as_text=True)
    assert "Station History" not in page
    # Shown as text, not as a field to type in (sent back unchanged; the server keeps them anyway, below).
    assert re.search(r'type="hidden" name="name"', page) and re.search(rf'type="hidden" name="{key}"', page)
    assert not re.search(r'type="text" name="name"', page) and not re.search(rf'type="text" name="{key}"', page)
    token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    version = re.search(r'name="version" value="([^"]*)"', page).group(1)
    form = {"version": version, "name": "ZZ-CHANGED", key: "ZZ-CHANGED-NUMBER"}
    if other:
        form[other] = "ZZ CHANGED VALUE"
    from flask_login import login_user
    from database.connection import db
    from database.models import User
    from records import laboratories as views
    from clients import _user_id
    uid = _user_id(app, "Laboratory Custodian")
    with app.test_request_context(f"/my/laboratories/stations/{sid}", method="POST", data=form):
        try:
            login_user(db.session.get(User, uid))
            assert views.lab_station.__wrapped__(sid).status_code == 302 if hasattr(views.lab_station, "__wrapped__") \
                else views.lab_station(sid).status_code == 302
            kept = db.session.get(LabStation, sid)
            assert kept.name == name and rules.detail_of(kept, key) == number  # both kept as they were
            if other:
                assert rules.detail_of(kept, other) == "ZZ CHANGED VALUE"  # the other values are saved
        finally:
            db.session.rollback()


# ------------------------------------------------------------------ serial numbers -> official Property Numbers
def test_the_serial_number_is_read_from_an_it_asset_description():
    assert rules.serial_in("CPU (COOLER MASTER MESH) MODEL TD500V2-KGNN-S00 SERIAL NO. TD500V2KGNNS001233202454") \
        == "TD500V2KGNNS001233202454"
    assert rules.serial_in("MONITOR (ACER) S/N: mmtf4ss0051824h90n9") == "MMTF4SS0051824H90N9"
    assert rules.serial_in("SERIAL NUMBER 2449-MRRM FK1T") == "2449MRRM"  # stops at a space
    assert rules.serial_in("TABLE, WOODEN") is None
    assert rules.plain_serial(" mb520-kgnns 0012 ") == "MB520KGNNS0012"


def test_a_files_property_number_is_shown_as_serial_number_with_the_matched_property_number(monkeypatch):
    monkeypatch.setattr(rules, "match_serials", lambda serials: {"SN-1".replace("-", ""): "2025-05-030-0311-20"})
    view = {"headers": ["PC #", "PROPERTY NUMBER", "CLEAN"], "rows": [["1", "sn-1", "YES"], ["2", "SN-404", "YES"]],
            "station_index": 0, "total": 2}
    shown = rules.with_property_numbers(view)
    assert shown["headers"] == ["PROPERTY NUMBER", "PC #", "SERIAL NUMBER", "CLEAN"]  # the real one first
    assert shown["rows"] == [["2025-05-030-0311-20", "1", "sn-1", "YES"], ["", "2", "SN-404", "YES"]]  # "" = Unmatched
    assert shown["property_index"] == 0 and shown["station_index"] == 1
    assert view["headers"] == ["PC #", "PROPERTY NUMBER", "CLEAN"]  # the file's own view is not changed
    assert rules.with_property_numbers({"headers": ["PC #", "CLEAN"], "rows": []})["property_index"] is None


def test_serial_numbers_are_matched_with_the_it_asset_records(app):
    from database.models import ItAsset
    with app.app_context():
        asset = next((a for a in ItAsset.query.limit(500) if rules.serial_in(a.description)), None)
        if asset is None:
            pytest.skip("no IT asset with a serial number in its description")
        serial = rules.serial_in(asset.description)
        found = rules.match_serials([serial.lower(), "ZZ-NOT-A-SERIAL-0000"])
        assert found == {serial: asset.property_number}  # an unknown serial gets nothing, not a wrong number


def test_the_export_has_the_serial_number_and_its_property_number(monkeypatch):
    monkeypatch.setattr(rules, "match_serials", lambda serials: {"SN1": "2025-05-030-0311-20"})
    lab = _lab([{"key": "station", "label": "PC #", "kind": "station"},
                {"key": "c_property_number", "label": "PROPERTY NUMBER", "kind": "text"},
                {"key": "c_clean", "label": "CLEAN", "kind": "text"}],
               [SimpleNamespace(name="1", assets=[], details={"c_property_number": "SN1", "c_clean": "YES"}),
                SimpleNamespace(name="2", assets=[], details={"c_property_number": "SN-404"})])
    lab.room = lab.building = ""
    asset = SimpleNamespace(acquisition_year=2025, acquisition_date_text="2025")
    monkeypatch.setattr(rules, "assets_by_number", lambda numbers: {"2025-05-030-0311-20": asset})
    monkeypatch.setattr(rules.assets, "today", lambda: __import__("datetime").date(2026, 12, 23))
    monkeypatch.setattr(rules.assets, "shelf_life_years", lambda: 5)  # the default setting, without the database
    monkeypatch.setattr(rules, "labs_query", lambda filters: SimpleNamespace(
        limit=lambda n: SimpleNamespace(all=lambda: [(lab,)])))
    [(found, headings, rows)] = rules.export_labs({})
    assert found is lab
    # Its stations table's columns, in order: Property Number, the PC column, its own (as Serial Number), Shelf Life.
    assert [label for _key, label in headings] == ["PROPERTY NUMBER", "PC #", "SERIAL NUMBER", "CLEAN", "SHELF LIFE"]
    keys = [key for key, _label in headings]
    first, second = ({keys[i]: row.get(keys[i]) for i in range(len(keys))} for row in rows)
    assert list(first.values()) == ["2025-05-030-0311-20", "1", "SN1", "YES", "4 years left"]
    assert list(second.values()) == ["Unmatched", "2", "SN-404", "", None]  # no IT asset: no shelf life


def test_a_chosen_file_is_shown_without_property_numbers_until_imported(custodian):
    form = custodian.get("/my/laboratories/new").get_data(as_text=True)
    token = re.search(r'name="csrf_token" value="([^"]+)"', form).group(1)
    rows = [["PC #", "PROPERTY NUMBER", "CLEAN"], ["1", "ZZ-SERIAL-1", "YES"]]
    result = custodian.post("/my/laboratories/new/count", data={
        "csrf_token": token, "file": (io.BytesIO(_xlsx(rows)), "lab.xlsx")}, content_type="multipart/form-data").get_json()
    assert result["headers"] == ["PC #", "PROPERTY NUMBER", "CLEAN"] and "property_index" not in result


def test_an_it_assets_page_shows_its_laboratory_record(app):
    """Matched the other way round: an IT asset's serial number (in its description) finds its station's record."""
    from database.models import Laboratory
    with app.app_context():
        for lab in Laboratory.query.all():
            for key in rules.serial_columns(lab):
                matched = rules.match_serials(rules.detail_of(s, key) for s in lab.stations)
                found = rules.assets_by_number(matched.values())
                for station in lab.stations:
                    number = matched.get(rules.plain_serial(rules.detail_of(station, key)))
                    if number in found:
                        record = rules.station_record(found[number])
                        assert record and record["station"].station_id == station.station_id
                        assert ("SERIAL NUMBER", rules.detail_of(station, key)) in record["rows"] or \
                               ("Serial Number", rules.detail_of(station, key)) in record["rows"]
                        return
        pytest.skip("no laboratory record matches an IT asset")
    assert rules.station_record(SimpleNamespace(description="TABLE, WOODEN")) is None


def test_putting_an_item_at_a_station_keeps_its_location_and_assigned_to(monkeypatch):
    """The laboratory never changes an item's own fields: its Location and Assigned To stay as imported."""
    from services import audit
    logged = []
    monkeypatch.setattr(audit, "log_event", lambda action, **kw: logged.append(action))
    for name in ("touch", "station_remark", "label_of", "asset_label"):
        monkeypatch.setattr(rules, name, lambda *args, **kw: "")
    asset = SimpleNamespace(location="Computer Lab 1 – Station 01", assigned_to="PC Set 01", station=None, station_slot=None)
    station = SimpleNamespace(lab=SimpleNamespace(name="Laboratory 1"))
    rules.place_asset(asset, station, "c_system_unit", SimpleNamespace(id=1))
    assert asset.station is station and asset.station_slot == "c_system_unit"
    assert asset.location == "Computer Lab 1 – Station 01" and asset.assigned_to == "PC Set 01"
    assert logged == [rules.ASSET_PLACED]  # no Location change logged


def test_a_laboratory_can_be_exported_on_its_own(app, custodian, audit_entries):
    """A laboratory's page has Export: one sheet, named after it, with its name and room on top and its stations."""
    from openpyxl import load_workbook
    from database.models import Laboratory
    with app.app_context():
        lab = Laboratory.query.order_by(Laboratory.lab_id).first()
        if lab is None:
            pytest.skip("no laboratory in the database")
        lab_id, name, stations = lab.lab_id, lab.name, len(lab.stations)
    assert f"/my/laboratories/{lab_id}/export" in custodian.get(f"/my/laboratories/{lab_id}").get_data(as_text=True)
    response = custodian.get(f"/my/laboratories/{lab_id}/export")
    assert response.status_code == 200
    sheet = load_workbook(io.BytesIO(response.data)).active
    assert sheet["A1"].value == name and sheet.max_row == 4 + stations

