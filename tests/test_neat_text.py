"""The words of imported files in one style on the pages (services/shared/neat_text.py); what is saved stays as it was."""
import re

import pytest

from services.shared.neat_text import neat
from test_asset_imports import _asset, _confirm, _upload, _xlsx, app, world  # noqa: F401 - fixture


@pytest.mark.parametrize("written, shown", [
    ("TEST", "Test"), ("test", "Test"), ("Test", "Test"), ("𝐓𝐄𝐒𝐓", "Test"), ("COMPUTER LAB I 303", "Computer Lab I 303"),
    ("CPU (COOLER MASTER MESH) MODEL TD500V2-KGNN-S00 SERIAL NO. TD500V2KGNNS0012", "CPU (Cooler Master Mesh) Model TD500V2-KGNN-S00 Serial No. TD500V2KGNNS0012"),
    ("SERIAL #:CGXCWZWMC COLOR: BLUE", "Serial #:CGXCWZWMC Color: Blue"), ("FLOOR MOUNTED (4.0HP) W/ LABOR AND MATERIALS", "Floor Mounted (4.0HP) w/ Labor and Materials"),
    ("OFFICE OF THE REGISTRAR", "Office of the Registrar"), ("C3 NEW BLDG 2 ROOM 302 RIGHT", "C3 New Bldg 2 Room 302 Right"), ("CCSFP", "CCSFP"), ("GC", "GC"),
    ("cpu (acer)", "CPU (Acer)"), ("needs a new keyboard and mouse next week", "Needs a new keyboard and mouse next week"),
    ("For transfer to Maria Basilio/FS", "For transfer to Maria Basilio/FS"), ("2025-05-030-0049-20", "2025-05-030-0049-20"), ("83,000.00", "83,000.00"), ("", ""), (None, None)])
def test_one_style_and_codes_stay(written, shown):
    assert neat(written) == shown and neat(neat(written)) == shown


@pytest.mark.parametrize("written, column, shown", [
    ("GC", "condition", "Good Condition"), (" gc ", "Condition", "Good Condition"), ("G.C.", "2025 Condition", "Good Condition"), ("GC", "Status", "Good Condition"),
    ("GC", "Supplier", "GC"), ("GC 24 inch", "condition", "GC 24 inch"), ("for repair", "condition", "For Repair")])
def test_gc_is_good_condition(written, column, shown):
    assert neat(written, column) == shown


def test_the_column_tells_people_and_codes():
    assert neat("ANA M. DELA CRUZ III", "Accountable Person") == neat("ana m. dela cruz iii", "assigned_to") == "Ana M. Dela Cruz III"
    assert neat("ABCDEF", "Serial No.") == neat("ABCDEF", "Property Code") == "ABCDEF" and neat("PCS", "Unit") == "Pcs"


def test_the_pages_show_it_and_the_record_keeps_the_files_own(world):
    from database.connection import db
    head = ["Property No.", "Description", "Accountable Person", "Location", "Condition"]
    _confirm(world, _upload(world, _xlsx([head, ["ZZ-T-1", "OFFICE TABLE", "ANA CRUZ", "COM LAB", "serviceable"], ["ZZ-T-2", "office table", "ana cruz", "com lab", "SERVICEABLE"]])))
    page = world.get("/my/it-assets").get_data(as_text=True)
    assert page.count("<div>Office Table</div>") == page.count("<div>Serviceable</div>") == page.count("<div>Com Lab</div>") == 2 and "<div>COM LAB" not in page
    asset = _asset("ZZ-T-1")
    assert (asset.description, asset.accountable_person, asset.location) == ("OFFICE TABLE", "ANA CRUZ", "COM LAB")  # what an export gives
    edit = world.get(f"/my/it-assets/{asset.asset_id}/edit").get_data(as_text=True)
    form = {n: re.search(rf'name="{n}"[^>]*value="([^"]*)"', edit)[1] for n in ("csrf_token", "version", "condition", "location")}
    assert (form["location"], form["condition"]) == ("Com Lab", "Serviceable")
    world.post(f"/my/it-assets/{asset.asset_id}/edit", data=form)  # saved as it was shown: nothing changed
    db.session.expire_all()
    assert _asset("ZZ-T-1").location == "COM LAB"
    world.post(f"/my/it-assets/{asset.asset_id}/edit", data=form | {"location": "Room 9"})
    db.session.expire_all()
    assert _asset("ZZ-T-1").location == "Room 9"


def test_the_location_of_a_pc_is_not_typed(world):
    from database.connection import db
    head = ["Property No.", "Description", "Location", "Condition"]
    _confirm(world, _upload(world, _xlsx([head, ["ZZ-T-1", "CPU (ACER)", "COM LAB", "Good"]])))
    asset, before = _asset("ZZ-T-1"), _asset("ZZ-T-1").location
    edit = world.get(f"/my/it-assets/{asset.asset_id}/edit").get_data(as_text=True)
    assert 'name="location"' not in edit and 'name="condition"' in edit and ">Location<" in edit  # shown, not a field
    form = {n: re.search(rf'name="{n}"[^>]*value="([^"]*)"', edit)[1] for n in ("csrf_token", "version")}
    world.post(f"/my/it-assets/{asset.asset_id}/edit", data=form | {"location": "Room 9", "condition": "For Repair"})
    db.session.expire_all()
    assert (_asset("ZZ-T-1").location, _asset("ZZ-T-1").condition) == (before, "For Repair")


def test_a_proposals_tables_and_a_kept_file_are_in_the_same_style(app):
    from flask import render_template
    cell = lambda text: {"text": text, "number": False, "rows": 1, "columns": 1}
    with app.test_request_context("/"):
        budget = {"sections": [{"name": "Procurement", "items": 1, "total": None, "columns": [{"key": "particulars", "label": "PARTICULARS"}, {"key": "unit", "label": "UNIT"}],
                                "rows": [{"kind": "item", "cells": [cell("BOND PAPER A4"), cell("REAM")]}]}], "grand_total": None, "notes": [], "message": ""}
        page = render_template("procurement_officer/_proposal_budget.html", budget=budget, name="a.pdf")
    assert ">Bond Paper A4<" in page and ">Ream<" in page and ">Particulars<" in page
    assert neat("DR-ABC", "Delivery Receipt No.") == "DR-ABC" and neat("JUAN CRUZ", "Received By") == "Juan Cruz"
