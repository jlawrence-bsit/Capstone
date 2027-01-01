"""The PCs of an imported IT asset file go into the laboratories once the custodian says so (services/lab_custodian/pc_distribution.py):
oldest first, at most 40 a laboratory, the ones with room first, then new ones, each only for 37 to 40 PCs.

The page tests leave nothing in the database (see test_asset_imports.world)."""

import re
from datetime import date
from types import SimpleNamespace

import pytest

from clients import app  # noqa: F401 - fixture
from services.lab_custodian import laboratories as labs
from services.lab_custodian import pc_distribution as rules
from services.shared import activity_text
from test_asset_imports import _asset, _confirm, _upload, _xlsx, world  # noqa: F401 - fixture


# ------------------------------------------------------------------ the rules
def test_laboratories_with_room_are_filled_before_a_new_one_is_added():
    assert rules.share_out(45, [35]) == ([5], [40])  # the example of the request
    assert rules.share_out(36, []) == ([], []) and rules.share_out(76, [])[1] == [40]  # fewer than 37: no laboratory for them
    assert rules.share_out(37, []) == ([], [37]) and rules.share_out(79, []) == ([], [40, 39])
    assert rules.share_out(165, []) == ([], [40, 40, 40, 40])  # nor for the 5 left over
    assert rules.share_out(95, [40, 38, 55, 30]) == ([0, 2, 0, 10], [40, 40])  # over 40: left alone
    assert rules.share_out(3, [38, 10]) == ([2, 1], [])
    assert rules.share_out(0, [10]) == ([0], [])


def test_the_example_of_the_request_from_2023_to_2026():
    have, waiting, after = [], 0, []
    for delivery in (35, 40, 75, 35):
        given, new = rules.share_out(waiting + delivery, have)
        waiting += delivery - sum(given) - sum(new)
        have = [a + b for a, b in zip(have, given)] + new
        assert all(n == 40 for n in have)  # none is made for a few
        after.append((len(have), waiting))
    assert after == [(0, 35), (1, 35), (3, 30), (4, 25)]  # those left over count with the next delivery


def test_names_go_on_from_the_ones_in_use():
    assert rules.new_lab_names([], 2) == ["Laboratory 1", "Laboratory 2"]
    assert rules.new_lab_names(["Lab 2", "Computer Laboratory 4", "Speech Lab", "Room 301"], 1) == ["Laboratory 5"]
    assert rules.next_pc_names([], 2) == ["1", "2"]
    assert rules.next_pc_names(["1", "2", "35"], 2) == ["36", "37"]
    assert rules.next_pc_names(["PC-08", "PC-09", "Server"], 2) == ["PC-10", "PC-11"]


def test_oldest_first_and_unknown_last():
    pc = lambda id_, number, year=None: SimpleNamespace(asset_id=id_, property_number=number, acquisition_year=year)
    pcs = [pc(1, "A-1"), pc(2, "2025-10", 2025), pc(3, "2025-9", 2025), pc(4, "Z", 2023), pc(5, "2025-1", 2025)]
    order = sorted(pcs, key=lambda a: rules.age_key(a, {5: date(2025, 3, 2), 2: date(2025, 1, 15)}))
    assert [a.asset_id for a in order] == [4, 3, 2, 5, 1]


def test_the_activity_logs_say_it_was_automatic():
    write = {"LAB_CREATED": activity_text._lab_created, "LAB_STATIONS_ADDED": activity_text._stations_added}
    text = lambda action, remarks: write[action](remarks, None)
    assert text("LAB_CREATED", "Laboratory Laboratory 2 added with 40 stations; from the import of “a (1).xlsx”") == \
        "Laboratory “Laboratory 2” was added automatically with 40 PCs from the inventory file “a (1).xlsx”."
    assert text("LAB_STATIONS_ADDED", "Laboratory Laboratory 1: 5 stations added (36 to 40); from the import of “a (1).xlsx”") == \
        "5 PCs were added automatically to “Laboratory 1” from the inventory file “a (1).xlsx”: 36 to 40."
    assert text("LAB_STATIONS_ADDED", "Laboratory Laboratory 1: 5 stations added (36 to 40); from the import of “a.xlsx”, “b.xlsx”") == \
        "5 PCs were added automatically to “Laboratory 1” from the inventory files “a.xlsx”, “b.xlsx”: 36 to 40."
    assert text("LAB_CREATED", "Laboratory Lab 9 (Room 2) added with 0 stations") == "Laboratory “Lab 9” (Room 2) was added with 0 PCs."


# ------------------------------------------------------------------ on the pages
@pytest.fixture
def empty(world):
    """No laboratories (inside the transaction that is rolled back)."""
    from database.connection import db
    from database.models import ItAsset, Laboratory
    ItAsset.query.filter(ItAsset.station_id.isnot(None)).update({"station_id": None, "station_slot": None})
    Laboratory.query.delete()
    db.session.flush()
    return world


def _room(*names):
    """Laboratories made by the custodian, with no PC yet."""
    from database.connection import db
    from database.models import Laboratory
    db.session.add_all([Laboratory(name=name, station_columns=labs.saved_columns(labs.SLOTS, station=rules.HEADING)) for name in names])
    db.session.flush()


def _pcs(first, count, when, kind="CPU (ACER)"):
    return [[f"ZZ-PC-{n}", kind, f"ZZSNPC{n:04d}", when] for n in range(first, first + count)]


def _import(client, rows, name="zz.xlsx"):
    _confirm(client, _upload(client, _xlsx([["Property No.", "Description", "Serial No.", "Acquisition Date"], *rows]), name))
    return _assign(client)


def _assign(client, left=0):
    """Yes, Assign Now on the pop-up after an import, when it asks. Returns the page that follows."""
    page = client.get("/my/it-assets").get_data(as_text=True)
    if ' data-ask' not in page:
        return page
    assert ' data-ask' not in client.get("/my/it-assets").get_data(as_text=True)  # it asks once
    sent = client.post("/my/it-assets/assign-laboratories", data={"csrf_token": re.search(r'name="csrf_token" value="([^"]+)"', page)[1]})
    assert sent.status_code == 302 and sent.location == "/my/it-assets"
    after = client.get("/my/it-assets").get_data(as_text=True)
    assert _said(client.get("/my/it-assets").get_data(as_text=True)) is None  # said once
    assert after.count('class="is-waiting"') <= left and 'id="assign-pcs"' not in after
    return after


def test_nothing_is_assigned_until_the_custodian_says_so(empty):
    _room("Laboratory 1")
    head = ["Property No.", "Description", "Serial No.", "Acquisition Date", "Location"]
    first = [row + ["COM LAB 4"] for row in _pcs(1, 3, "2024")] + [["ZZ-PRN-1", "Printer (EPSON)", "ZZSNPRN1", "2023", "Registrar"]]
    _confirm(empty, _upload(empty, _xlsx([head, *first]), "one.xlsx"))
    page = empty.get("/my/it-assets").get_data(as_text=True)
    assert ' data-ask' in page and "Assign 3 new PCs to laboratories?" in page and "File imported successfully." in page
    assert _labs() == {"Laboratory 1": []} and _asset("ZZ-PC-1").location == rules.STORAGE  # nothing was assigned
    assert _asset("ZZ-PRN-1").location == "Registrar" and "COM LAB 4" not in page and "<strong>3 PCs</strong> awaiting laboratory assignment" in page
    ours = lambda html: html.count('class="is-waiting"')
    others = ours(page) - 3
    assert others == 0 and "data-fact-assigned" not in page  # the PCs, not the printer; no Assignment filter
    # Not yet: they stay pending, and are not asked about at every visit
    page = empty.get("/my/it-assets").get_data(as_text=True)
    assert ' data-ask' not in page and "data-assign-open" in page and ours(page) == 3
    assert 'class="is-waiting"' in empty.get("/my/it-assets/all?q=ZZ-PC-").get_data(as_text=True)
    # another import: both are assigned together, the oldest first, and get their laboratory as Location
    _confirm(empty, _upload(empty, _xlsx([head, *[row + ["COM LAB 5"] for row in _pcs(50, 2, "2023")]]), "two.xlsx"))
    _assign(empty)
    assert _where("ZZ-PC-50") == [("Laboratory 1", "1")] and _where("ZZ-PC-1") == [("Laboratory 1", "3")]
    assert _asset("ZZ-PC-1").location == _asset("ZZ-PC-51").location == "Laboratory 1" and _asset("ZZ-PRN-1").location == "Registrar"
    # an import with no new PC does not ask
    _confirm(empty, _upload(empty, _xlsx([head, *first]), "one.xlsx"))
    assert ' data-ask' not in empty.get("/my/it-assets").get_data(as_text=True)


def test_the_pop_up_says_which_laboratories_will_be_created(empty):
    def listed(page, id_):
        """[(laboratory, whether it is marked New, PCs)] of a pop-up."""
        dialog = re.search(rf'<dialog[^>]*id="{id_}".*?</dialog>', page, re.S)[0]
        return dialog, [(name, bool(new), int(n)) for name, new, n in re.findall(
            r'placed-pcs-lab">([^<]+?)( <span class="placed-pcs-new">New</span>)?</span><span>(\d+) PCs?<', dialog)]
    _room("Laboratory 1")
    _import(empty, _pcs(1, 30, "2023"))
    head = ["Property No.", "Description", "Serial No.", "Acquisition Date"]
    _confirm(empty, _upload(empty, _xlsx([head, *_pcs(101, 55, "2024")]), "two.xlsx"))
    page = empty.get("/my/it-assets").get_data(as_text=True)
    ask, places = listed(page, "assign-pcs")
    assert places == [("Laboratory 1", False, 10), ("Laboratory 2", True, 40), ("Not assigned yet", False, 5)]
    assert "Assign 50 new PCs to laboratories?" in ask and "1 new laboratory will be created" in ask and list(_labs()) == ["Laboratory 1"]  # only said, not done
    # A click on one shows its PCs: those it then really gets.
    told = empty.get("/my/it-assets/assign-laboratories/pcs").get_json()
    left = told.pop("")
    assert {name: len(pcs) for name, pcs in told.items()} == {name: n for name, _, n in places[:-1]} and len(left) == 5 and list(_labs()) == ["Laboratory 1"]
    assert all(number.startswith("ZZ-PC-") and "CPU" in words.upper() for pcs in told.values() for number, words in pcs)
    empty.post("/my/it-assets/assign-laboratories", data={"csrf_token": re.search(r'name="csrf_token" value="([^"]+)"', page)[1]})
    assert all({_where(number)[0][0] for number, _ in pcs} == {name} for name, pcs in told.items())
    done = empty.get("/my/it-assets").get_data(as_text=True)
    assert _said(done) == "50 PCs assigned to laboratories." and "placed-pcs-title" not in done and {name: len(pcs) for name, pcs in _labs().items()} == {"Laboratory 1": 40, "Laboratory 2": 40}
    assert all(_where(number) == [] for number, _ in left)
    # No room, and not enough for a new one: it does not ask, and they go on waiting.
    _confirm(empty, _upload(empty, _xlsx([head, *_pcs(201, 3, "2025")]), "three.xlsx"))
    page = empty.get("/my/it-assets").get_data(as_text=True)
    assert 'id="assign-pcs"' not in page and "data-assign-open" not in page and page.count('class="is-waiting"') == 3
    assert "<strong>8 PCs</strong> awaiting laboratory assignment" in page and "is created when" not in page
    # The button opens Add Laboratory with them chosen: a person decides.
    assert 'href="/my/laboratories/new?waiting=1">Assign to a Laboratory</a>' in page
    form = empty.get("/my/laboratories/new?waiting=1").get_data(as_text=True)
    assert form.count('name="asset"') == form.count(" checked") == 8 and "8 of 40 selected" in form and 'name="name" value="Laboratory 3"' in form
    assert form.count('href="/my/it-assets"') >= 3 and " checked" not in empty.get("/my/laboratories/new").get_data(as_text=True)
    token = {"csrf_token": re.search(r'name="csrf_token" value="([^"]+)"', page)[1]}
    empty.post("/my/it-assets/assign-laboratories", data=token)  # pressed on a page that was open before
    assert "Nothing was assigned" in empty.get("/my/it-assets").get_data(as_text=True) and len(_labs()) == 2
    # Room for all in a laboratory made by hand: nothing is created, and nothing is said about it.
    _room("Laboratory 3")
    ask, places = listed(empty.get("/my/it-assets").get_data(as_text=True), "assign-pcs")
    assert places == [("Laboratory 3", False, 8)] and "will be created" not in ask


def _said(page):
    """The success note after an assignment, or None."""
    found = re.search(r"[\d,]+ PCs? assigned to laboratories\.", page)
    return found and found[0]


def _labs():
    from database.connection import db
    from database.models import Laboratory
    db.session.expire_all()
    return {lab.name: [s.name for s in lab.stations] for lab in Laboratory.query.order_by(Laboratory.lab_id)}


def _where(number):
    labs.forget_records()
    found = labs.places([number]).get(number, [])
    return [(lab.name, station.name) for lab, station, _ in found]


def test_deliveries_fill_the_laboratories_one_after_the_other(empty):
    _room("Laboratory 1")
    page = _import(empty, _pcs(1, 35, "2023") + [["ZZ-MON-1", "Monitor (AOC)", "ZZSNMON1", "2023"], ["ZZ-LAP-1", "Laptop (ACER)", "ZZSNLAP1", "2023"]])
    assert _said(page) == "35 PCs assigned to laboratories."
    assert {name: len(pcs) for name, pcs in _labs().items()} == {"Laboratory 1": 35}  # the PCs only
    assert _where("ZZ-PC-1") == [("Laboratory 1", "1")]

    page = _import(empty, _pcs(100, 44, "05/20/2024") + _pcs(150, 1, "01/10/2024"))
    assert _said(page) == "45 PCs assigned to laboratories."
    assert {name: len(pcs) for name, pcs in _labs().items()} == {"Laboratory 1": 40, "Laboratory 2": 40}
    assert _where("ZZ-PC-150") == [("Laboratory 1", "36")]  # the oldest of the delivery, whatever its place in the file
    assert _where("ZZ-PC-1") == [("Laboratory 1", "1")]  # nobody moved
    assert _asset("ZZ-PC-1").location == "Laboratory 1" and _asset("ZZ-MON-1").location is None  # also without a Location column

    page = _import(empty, _pcs(1, 35, "2023"))  # the same PCs again: nothing to place
    assert _said(page) is None and len(_labs()) == 2
    from database.models import Laboratory
    for lab in Laboratory.query.all():
        html = empty.get(f"/my/laboratories/{lab.lab_id}").get_data(as_text=True)
        assert html.count('class="station-asset"') == 40 and "PC #" in html
        assert empty.get(f"/my/laboratories/{lab.lab_id}/export").status_code == 200


def test_37_pcs_are_enough_for_a_new_laboratory_and_the_next_fill_it(empty):
    page = _import(empty, _pcs(1, 36, "2023"))
    assert _said(page) is None and 'id="assign-pcs"' not in page and _labs() == {}
    assert _said(_import(empty, _pcs(50, 1, "2024"))) == "37 PCs assigned to laboratories."
    assert _said(_import(empty, _pcs(60, 3, "2025"))) == "3 PCs assigned to laboratories."
    assert {name: len(pcs) for name, pcs in _labs().items()} == {"Laboratory 1": 40}


@pytest.mark.parametrize("description, is_pc, is_mac", [
    ("Desktop Computer Model NO: A2873 Color: Ocean Blue Serial #: X", True, True), ("iMac 24-inch M3", True, True), ("Mac mini", True, True),
    ("APPLE IMAC (24)", True, True), ("Desktop Computer (Apple)", True, True), ("Mac PC", True, True), ("Mac Studio", True, True),
    ("Desktop Computer Processor: Intel i7 MAC address 00:1A", True, False), ("CPU (ACER) Color: Apple Green", True, False), ("CPU (ACER)", True, False),
    ("MacBook Pro", False, False), ("Magic Keyboard for iMac", False, True), ("iMac stand", False, True)])
def test_what_is_a_mac(description, is_pc, is_mac):
    pc = SimpleNamespace(description=description)
    assert (labs.slot_for(pc) == "system_unit", labs.is_mac(description)) == (is_pc, is_mac)


def test_names_of_the_laboratories_for_macs():
    assert rules.new_mac_lab_names(["Laboratory 1", "Macarena Lab"], 2) == ["Mac Laboratory", "Mac Laboratory 2"]
    assert rules.new_mac_lab_names(["Mac Laboratory"], 1) == ["Mac Laboratory 2"] and rules.new_mac_lab_names(["iMac Lab 3"], 1) == ["Mac Laboratory 4"]
    assert rules.new_lab_names(["Laboratory 1", "Mac Laboratory 7"], 1) == ["Laboratory 2"]
    assert rules.share_out_macs(5, []) == ([], [5]) and rules.share_out_macs(5, [40]) == ([0], []) and rules.share_out_macs(45, []) == ([], [40])


def test_macs_get_a_laboratory_of_their_own(empty):
    mac = lambda first, count, when: _pcs(first, count, when, "Desktop Computer Model NO: A2873")
    counts = lambda: {name: len(pcs) for name, pcs in _labs().items()}
    _confirm(empty, _upload(empty, _xlsx([["Property No.", "Description", "Serial No.", "Acquisition Date"], *mac(1, 3, "2020"), *_pcs(100, 42, "2023")])))
    told = empty.get("/my/it-assets/assign-laboratories/pcs").get_json()
    page = _assign(empty, left=2)
    assert _said(page) == "43 PCs assigned to laboratories."
    assert _where("ZZ-PC-1") == [("Mac Laboratory", "1")] and _where("ZZ-PC-100") == [("Laboratory 1", "1")]
    assert [number for number, _ in told["Mac Laboratory"]] == ["ZZ-PC-1", "ZZ-PC-2", "ZZ-PC-3"] and len(told[""]) == 2
    # The 2 other PCs do not take the places left with the Macs; the next Macs do, also one that only its Brand says is one.
    head = ["Property No.", "Description", "Brand", "Serial No.", "Acquisition Date"]
    _confirm(empty, _upload(empty, _xlsx([head, ["ZZ-PC-9", "Desktop Computer", "Apple", "ZZSNPC0009", "2024"],
                                          ["ZZ-PC-8", "iMac", "", "ZZSNPC0008", "2024"]]), "b.xlsx"))
    assert _said(_assign(empty, left=2)) == "2 PCs assigned to laboratories."
    assert counts() == {"Laboratory 1": 40, "Mac Laboratory": 5} and len(rules.waiting()) == 2
    from database.connection import db
    from database.models import ItAsset
    ours = db.session.query(ItAsset.property_number).filter(ItAsset.property_number.like("ZZ-PC-_"), labs.pcs())
    assert {n for (n,) in ours} == {f"ZZ-PC-{n}" for n in (1, 2, 3, 8, 9)}  # PCs in the query of the serviceable life too


def test_a_place_left_empty_is_used_again(empty):
    from database.connection import db
    _import(empty, _pcs(1, 40, "2023"))
    asset = _asset("ZZ-PC-7")
    from database.models import AdminActivityLog
    db.session.add(AdminActivityLog(action=labs.ASSET_TAKEN, category="USER", remarks=labs.station_remark(
        asset.station, f"{labs.asset_label(asset)} removed from System Unit")))
    labs.take_asset(asset, SimpleNamespace(id=None), log=False)
    db.session.flush()
    labs.forget_records()
    assert rules.waiting() == set()  # taken out by a person: it does not wait for a new place
    assert _said(_import(empty, _pcs(50, 1, "2024"))) == "1 PC assigned to laboratories."
    assert _where("ZZ-PC-50") == [("Laboratory 1", "7")] and len(_labs()["Laboratory 1"]) == 40
    assert _said(_import(empty, _pcs(7, 1, "2023"))) is None  # listed by a file again: it waits, with no room for it
    assert rules.waiting() == {_asset("ZZ-PC-7").asset_id} and list(_labs()) == ["Laboratory 1"]


def _add(client, name, numbers=()):
    """Add Laboratory with the PCs of these Property Numbers ticked."""
    form = client.get("/my/laboratories/new").get_data(as_text=True)
    return client.post("/my/laboratories/new", data={"csrf_token": re.search(r'name="csrf_token" value="([^"]+)"', form)[1], "name": name,
                                                     "asset": [_asset(n).asset_id for n in numbers]})


def test_a_laboratory_is_added_with_the_chosen_unassigned_pcs(empty, monkeypatch):
    from database.models import Laboratory
    from services.shared import audit
    logged = []
    monkeypatch.setattr(audit, "log_event", lambda action, *args, **kw: logged.append(kw.get("remarks") or ""))
    _confirm(empty, _upload(empty, _xlsx([["Property No.", "Description", "Serial No.", "Acquisition Date"], *_pcs(1, 45, "2023"),
                                          ["ZZ-MAC-1", "IMAC 24", "ZZSNMAC1", "2024"], ["ZZ-MAC-2", "IMAC 24", "ZZSNMAC2", "2024"],
                                          ["ZZ-PRN-1", "PRINTER (EPSON)", "ZZSNPRN1", "2024"]])))
    ticked = lambda page: re.findall(r'name="asset" value="(\d+)" checked', page)
    page = empty.get("/my/laboratories/new").get_data(as_text=True)
    assert "ZZ-PC-45" in page and "ZZ-PRN-1" not in page and "0 of 40 selected" in page and not ticked(page)
    assert page.count('data-label="Type">Mac PC<') == 2 and page.count('data-label="Type">Windows PC<') >= 45
    # Too many, or a name in use: nothing is saved, and the ticks stay.
    numbers = [f"ZZ-PC-{n}" for n in range(1, 42)]
    sent = _add(empty, "Design Studio", numbers)
    assert sent.status_code == 400 and "at most 40 PCs" in sent.get_data(as_text=True) and len(ticked(sent.get_data(as_text=True))) == 41
    assert _add(empty, "Design Studio", ["ZZ-MAC-1", "ZZ-MAC-2"]).status_code == 302
    assert _add(empty, "design studio", ["ZZ-PC-1"]).status_code == 400 and _asset("ZZ-PC-1").station_id is None
    assert _asset("ZZ-MAC-1").location == "Design Studio" and _where("ZZ-MAC-2") == [("Design Studio", "2")]
    assert _add(empty, "Room of 10", numbers[:10]).status_code == 302
    lab = Laboratory.query.filter_by(name="Room of 10").one()
    assert len(lab.stations) == 10 and {_asset(n).location for n in numbers[:10]} == {"Room of 10"}
    said = [activity_text._asset_changed(r, None) for r in logged if r.startswith("Location of 10 ")]
    assert len(said) == 1 and said[0].startswith("The location of 10 PCs was changed to “Room of 10”, the new laboratory.")
    assert "Laboratory Room of 10 added with 10 stations" in logged
    page = empty.get("/my/laboratories/new").get_data(as_text=True)
    assert "ZZ-MAC-1" not in page and ">ZZ-PC-1<" not in page and ">ZZ-PC-11<" in page  # only those still unassigned
    # One assigned meanwhile, or not a PC: refused, nothing is added.
    assert _add(empty, "Another", ["ZZ-PC-1", "ZZ-PC-11"]).status_code == 409 and _add(empty, "Another", ["ZZ-PRN-1"]).status_code == 409
    assert Laboratory.query.filter_by(name="Another").count() == 0 and _asset("ZZ-PC-11").station_id is None
    # A laboratory with only Macs is one for Macs, whatever its name: the other PCs fill the other one.
    places, left = rules._plan([_asset(f"ZZ-PC-{n}") for n in range(11, 46)], rules._every_lab())
    assert [(name, len(pcs)) for _, name, pcs in places] == [("Room of 10", 30)] and len(left) == 5


def _lab_file(client, rows, lab=None, name="Laboratory 9"):
    """A laboratory's own file (its checklist), as the custodian imports it."""
    import io
    if lab is None:  # added empty, then its file on Edit
        from database.models import Laboratory
        assert _add(client, name).status_code == 302
        lab = Laboratory.query.filter_by(name=name).one()
    url = f"/my/laboratories/{lab.lab_id}/edit"
    html = client.get(url).get_data(as_text=True)
    body = _xlsx([["PC #", "PROPERTY NUMBER", "SYSTEM UNIT", "MONITOR", "ISSUES"], *rows])
    version = re.search(r'name="version" value="([^"]*)"', html)
    sent = client.post(url, data={"csrf_token": re.search(r'name="csrf_token" value="([^"]+)"', html)[1], "name": lab.name,
                                  "version": version[1] if version else "",
                                  "file": (io.BytesIO(body), "lab.xlsx")}, content_type="multipart/form-data")
    assert sent.status_code == 302, re.findall(r"<li>.*?</li>", sent.get_data(as_text=True))


def _everyone_once(numbers):
    labs.forget_records()
    found = labs.places(numbers)
    assert {n: len(p) for n, p in found.items()} == {n: 1 for n in numbers}


@pytest.fixture
def kept_files(tmp_path, monkeypatch):
    monkeypatch.setattr(labs, "keep_lab_file", lambda *args: None)


def test_a_laboratorys_own_file_is_followed(empty, kept_files):
    from database.models import Laboratory
    _room("Laboratory 1", "Laboratory 2")
    _import(empty, _pcs(1, 60, "2023"))
    numbers = [f"ZZ-PC-{n}" for n in range(1, 61)]
    lab = Laboratory.query.filter_by(name="Laboratory 1").one()
    # its checklist: PC 1 to 35 are other PCs than the ones placed there, some of them from Laboratory 2
    _lab_file(empty, [[n, f"ZZSNPC{n + 20:04d}", "GOOD", "OK", "NO ISSUE"] for n in range(1, 36)], lab)
    assert _where("ZZ-PC-55") == [("Laboratory 1", "35")] and _where("ZZ-PC-21") == [("Laboratory 1", "1")]
    _everyone_once(numbers)
    assert {name: len(pcs) for name, pcs in _labs().items()} == {"Laboratory 1": 40, "Laboratory 2": 20}
    html = empty.get(f"/my/laboratories/{lab.lab_id}").get_data(as_text=True)
    assert "Unmatched" not in html and html.count(">Good<") == 35 and html.count(">System Unit<") == 1
    # the next delivery goes on in the way of that file: named by the serial number
    _import(empty, _pcs(200, 20, "2024"))
    assert {name: len(pcs) for name, pcs in _labs().items()} == {"Laboratory 1": 40, "Laboratory 2": 40}
    _everyone_once(numbers + [f"ZZ-PC-{n}" for n in range(200, 220)])


def test_a_new_laboratory_from_its_file_takes_its_pcs(empty, kept_files):
    _room("Laboratory 1", "Laboratory 2")
    _import(empty, _pcs(1, 45, "2023"))
    _lab_file(empty, [[n, f"ZZSNPC{n:04d}", "GOOD", "OK", "NO ISSUE"] for n in range(1, 11)])
    assert {name: len(pcs) for name, pcs in _labs().items()} == {"Laboratory 1": 30, "Laboratory 2": 5, "Laboratory 9": 10}
    _everyone_once([f"ZZ-PC-{n}" for n in range(1, 46)])
    # PCs that come after are written the way of the laboratory they go to, and its page shows them matched
    _import(empty, _pcs(60, 50, "2024"))
    assert {name: len(pcs) for name, pcs in _labs().items()} == {"Laboratory 1": 40, "Laboratory 2": 40, "Laboratory 9": 15}
    from database.models import Laboratory
    lab = Laboratory.query.filter_by(name="Laboratory 9").one()
    html = empty.get(f"/my/laboratories/{lab.lab_id}").get_data(as_text=True)
    assert "Unmatched" not in html and html.count("ZZ-PC-") >= 15
    station = lab.stations[-1]
    assert (station.name, station.details["c_property_number"]) == ("15", "ZZSNPC0109") and station.assets == []


def test_a_pc_that_a_person_placed_never_moves(empty, kept_files):
    from database.connection import db
    from database.models import ItAsset, Laboratory, LabStation
    lab = Laboratory(name="Speech Lab", station_columns=[])
    station = LabStation(lab=lab, name="PC-01", position=1, details={})
    db.session.add_all([lab, station])
    db.session.flush()
    asset = ItAsset(property_number="ZZ-PC-1", description="CPU (ACER) SERIAL NO. ZZSNPC0001")
    db.session.add(asset)
    db.session.flush()
    labs.place_asset(asset, station, "system_unit", SimpleNamespace(id=None), log=False)
    db.session.flush()
    _import(empty, _pcs(1, 3, "2023"))
    assert _where("ZZ-PC-1") == [("Speech Lab", "PC-01")] and _labs() == {"Speech Lab": ["PC-01", "PC-02", "PC-03"]}


def test_a_restored_laboratory_takes_its_pcs_back(empty, kept_files):
    from database.connection import db
    from database.models import Laboratory
    from services.shared import deleted_records
    if not deleted_records.ready():
        pytest.skip("deleted records are not kept")
    someone = SimpleNamespace(id=None, full_name="ZZ")
    _room("Laboratory 1", "Laboratory 2")
    _import(empty, _pcs(1, 45, "2023"))
    _lab_file(empty, [[n, f"ZZSNPC{n:04d}", "GOOD", "OK", "NO ISSUE"] for n in range(1, 11)])
    lab = Laboratory.query.filter_by(name="Laboratory 9").one()
    deleted_records.keep_laboratory(lab, someone)
    db.session.delete(lab)
    db.session.flush()
    _import(empty, _pcs(1, 45, "2023"))
    assert {name: len(pcs) for name, pcs in _labs().items()} == {"Laboratory 1": 40, "Laboratory 2": 5}
    from database.models import DeletedRecord
    deleted_records.restore(DeletedRecord.query.order_by(DeletedRecord.deleted_id.desc()).first(), someone)
    assert _where("ZZ-PC-1") == [("Laboratory 9", "1")]
    _everyone_once([f"ZZ-PC-{n}" for n in range(1, 46)])


def test_the_location_of_a_file_becomes_the_laboratory(empty, monkeypatch):
    from services.shared import audit
    logged = []
    monkeypatch.setattr(audit, "log_event", lambda action, *args, **kw: logged.append((action, kw.get("remarks"))))
    _room("Laboratory 1", "Laboratory 2")
    head = ["Property No.", "Description", "Serial No.", "Acquisition Date", "Location"]
    rows = [row + ["COM LAB 4 NEW WEST BUILDING" if n else ""] for n, row in enumerate(_pcs(1, 42, "2023"))]
    rows.append(["ZZ-PRN-1", "Printer (EPSON)", "ZZSNPRN1", "2023", "Registrar"])
    body = _xlsx([head, *rows])

    def send():
        _confirm(empty, _upload(empty, body))
        return _assign(empty)

    page = send()
    assert _asset("ZZ-PC-1").location == _asset("ZZ-PC-40").location == "Laboratory 1" and _asset("ZZ-PC-42").location == "Laboratory 2"
    assert _asset("ZZ-PRN-1").location == "Registrar"  # in no laboratory
    assert "COM LAB 4" not in page and "Registrar" in page and page.count("<div>Laboratory 1</div>") == 40
    moved = [remarks for action, remarks in logged if action == "IT_ASSET_LOCATION_UPDATED"]
    assert moved == [
        "Location of 42 equipment items changed to “Storage Room”; from the import of “zz.xlsx”; before: COM LAB 4 NEW WEST BUILDING (41), blank (1)",
        "Location of 40 equipment items changed to “Laboratory 1”; from the import of “zz.xlsx”; before: Storage Room (40)",
        "Location of 2 equipment items changed to “Laboratory 2”; from the import of “zz.xlsx”; before: Storage Room (2)"]
    assert activity_text._asset_changed(moved[0], None) == (
        "The location of 42 PCs was changed to “Storage Room”, as they are not assigned to a laboratory. Inventory file: “zz.xlsx”. "
        "Before: COM LAB 4 NEW WEST BUILDING (41), blank (1).")
    assert activity_text._asset_changed(moved[2], None) == (
        "The location of 2 equipment items was changed to “Laboratory 2”, the laboratory they are in. Inventory file: “zz.xlsx”. "
        "Before: Storage Room (2).")
    logged.clear()  # the same file again changes nothing, and does not bring the old Location back
    assert "No changes detected." in send() and _asset("ZZ-PC-1").location == "Laboratory 1"
    assert not [1 for action, _ in logged if action == "IT_ASSET_LOCATION_UPDATED"]
    # PCs placed before this was there: the same file again sets it, and says so
    from database.connection import db
    _asset("ZZ-PC-3").location = "COM LAB 4 NEW WEST BUILDING"
    db.session.flush()
    assert "1 equipment item updated." in send() and _asset("ZZ-PC-3").location == "Laboratory 1"
    # a file without a Location column sets it too, for the PCs
    _asset("ZZ-PC-3").location = "Elsewhere"
    db.session.flush()
    _import(empty, _pcs(1, 5, "2023"))
    assert _asset("ZZ-PC-3").location == "Laboratory 1"


def test_a_pc_in_no_laboratory_is_in_the_storage_room(empty):
    from database.connection import db
    head = ["Property No.", "Description", "Serial No.", "Acquisition Date", "Location"]
    body = _xlsx([head, *[row + ["COM LAB 4"] for row in _pcs(1, 3, "2023")]])
    _confirm(empty, _upload(empty, body))
    assert {_asset(f"ZZ-PC-{n}").location for n in (1, 2, 3)} == {rules.STORAGE}
    for n in (1, 2):  # imported before this was there
        _asset(f"ZZ-PC-{n}").location = "COM LAB 4"
    db.session.flush()
    _confirm(empty, _upload(empty, body))
    page = empty.get("/my/it-assets").get_data(as_text=True)
    assert "2 equipment items updated." in page and page.count("<div>Storage Room</div>") == 3 and "COM LAB 4" not in page
    _confirm(empty, _upload(empty, body))
    assert "No changes detected." in empty.get("/my/it-assets").get_data(as_text=True)
