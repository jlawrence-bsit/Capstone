"""Laboratories imported from files with any columns (services/lab_custodian/laboratories.py): the serial number column
is found by its heading or its values, and a new file's columns take the place of the old ones on the pages. No database is used."""

from types import SimpleNamespace

import pytest
from flask import Flask, g

from services.lab_custodian import laboratories as rules


def _lab(headings, *rows, lab_id=None):
    keys = [f"k{n}" for n in range(len(headings))]
    lab = SimpleNamespace(name="Lab", lab_id=lab_id, room="", building="", stations=[], station_columns=[
        {"key": key, "label": label, "kind": "text"} for key, label in zip(keys, headings)])
    lab.stations = [SimpleNamespace(lab=lab, name=str(n), assets=[], details={k: v for k, v in zip(keys, row) if v})
                    for n, row in enumerate(rows, 1)]
    return lab


@pytest.fixture
def context():
    with Flask(__name__).app_context():
        g._asset_codes = [{"MB520KGNNS0012": {"2025-05-030-0301-20"}}, {"20180007": {"2018-0007"}}]
        g._imported_serials = {"SNFROMFILE1": {"2020-0001"}}
        yield


def test_the_serial_number_column_is_found_whatever_its_heading_is(context):
    rows = ["MB520-KGNNS 0012", "OK"], ["2018-0007", "OK"], ["ZZ-NONE-1", "OK"]
    assert rules.serial_columns(_lab(["ASSET TAG", "AIRCON"], *rows)) == ["k0"]
    assert rules.serial_columns(_lab(["CPU SERIAL NO.", "AIRCON"], ["ZZ-NONE-1", "OK"])) == ["k0"]
    assert rules.serial_columns(_lab(["AIRCON", "PROPERTY NUMBER"], ["OK", "ZZ"])) == ["k1"]
    assert rules.serial_columns(_lab(["AIRCON", "OS"], ["OK", "WINDOWS 11"])) == []
    # a remark that names an asset once is not the serial number column
    assert rules.serial_columns(_lab(["NOTE"], ["2018-0007"], ["BROKEN FAN 1"], ["LOOSE CABLE 2"])) == []
    assert rules.shown_heading("ASSET TAG", "Serial Number") == "ASSET TAG"


def test_an_asset_is_named_by_its_serial_number_or_its_property_number(context):
    found = rules.match_serials(["mb520-kgnns0012", "2018-0007", "SN FROM FILE 1", "ZZ-NONE", ""])
    assert found == {"MB520KGNNS0012": "2025-05-030-0301-20", "20180007": "2018-0007", "SNFROMFILE1": "2020-0001"}
    g._asset_codes[0]["TWICE1"] = {"A-1", "A-2"}
    assert rules.match_serials(["TWICE1"]) == {}  # two assets: not guessed


def test_the_pages_show_the_columns_of_the_last_file(context, monkeypatch):
    lab = _lab(["PROPERTY NUMBER", "CLEAN", "INTERNET", "ISSUES"], ["MB1", "YES", "CONNECTED", "NO ISSUE"], lab_id=7)
    headings = ["PROPERTY NUMBER", "Internet"]
    monkeypatch.setattr(rules, "_file_headings", lambda lab_id: headings)
    assert [label for _, label in rules.shown_columns(lab)] == ["PROPERTY NUMBER", "INTERNET"]
    assert lab.stations[0].details["k1"] == "YES"  # kept
    g.pop("_lab_file_headings")
    headings.clear()  # no kept file: every column
    assert len(rules.shown_columns(lab)) == 4


@pytest.mark.parametrize("headers, station", [
    (["PC #", "UNIT", "CLEAN"], 0), (["Computer No", "Asset Tag"], 0), (["CLEAN", "WORKSTATION NAME"], 1),
    (["No.", "PROPERTY NUMBER", "CLEAN"], 0), (["No.", "PC ID", "CLEAN"], 1), (["MONITOR", "CLEAN"], None)])
def test_the_pc_number_column_is_found(headers, station):
    assert rules.file_mapping(headers).get("station") == station


def test_an_import_is_worded_as_one_entry():
    from services.shared.activity_text import _labs_imported
    assert _labs_imported("Imported “13.xlsx” into Laboratory 1: 35 updated; columns added: RAM, STORAGE; 2 items taken off",
                          None) == ("The file “13.xlsx” was imported into “Laboratory 1”: 35 PCs updated. "
                                    "Columns added: RAM, STORAGE. 2 items taken off.")
    assert _labs_imported("Imported “a.csv” as the new laboratory LAB 2: 1 new", None) == \
        "Laboratory “LAB 2” was added from the file “a.csv”: 1 PC added."
    assert _labs_imported("Imported “a.csv”: 3 new, 2 updated", None).endswith("3 rows added and 2 rows updated.")


def _planned(monkeypatch, lab, count, empty=0):
    monkeypatch.setattr(rules, "ItAsset", SimpleNamespace(query=SimpleNamespace(all=lambda: [])))
    headers = ["PC #"] + [f"NEW {n}" for n in range(count + empty)]
    table = {"headers": headers, "rows": [[2, "1"] + ["OK"] * count + [""] * empty]}
    return rules.plan_import(table, rules.file_mapping(headers), lab)


def test_the_column_limit_counts_the_columns_of_the_file_only(context, monkeypatch):
    lab = _lab([f"OLD {n}" for n in range(19)], ["YES"] * 19)
    plan = _planned(monkeypatch, lab, 20, empty=3)  # 19 kept from earlier files; empty columns are left out
    assert not plan.errors and len(plan.entries[0]["columns"]) == 20
    refused = _planned(monkeypatch, lab, 21)
    assert len(refused.errors) == 1 and "has 21 columns" in refused.errors[0] and not refused.entries


def test_a_long_log_entry_opens_with_its_button():
    from pathlib import Path
    from jinja2 import DictLoader, Environment
    source = (Path(rules.__file__).parents[2] / "templates" / "shared/macros.html").read_text(encoding="utf8")
    macro = source[source.index("{% macro log_text"):]
    page = Environment(autoescape=True, loader=DictLoader({"m": macro})).from_string(
        "{% import 'm' as m %}{{ m.log_text(text) }}")
    assert page.render(text="Short <b>.") == "Short &lt;b&gt;."
    long = "The columns were changed to " + ", ".join(f"COLUMN {n}" for n in range(40)) + "."
    shown = page.render(text=long)
    start, rest = shown.split('<span class="log-rest" hidden>')
    assert len(start) <= 150 and start + rest.split("</span>")[0] == long and "aria-expanded" in rest
