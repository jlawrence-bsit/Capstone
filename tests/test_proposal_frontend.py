"""Import from Proposal in the browser: the real Add Delivery Record page and delivery.js, run in headless Microsoft Edge.

The page is rendered by the app, saved with its scripts and styles, and opened from disk. The server's answer is
replaced by the real extraction results of the test proposals (fetch is stubbed), so the test covers what the Items
List does with them: empty rows filled first, rows added, typed rows never touched, totals, count, duplicates, the
row tools, and that nothing is submitted.
"""

import hashlib
import json
import re
import shutil
import subprocess
import tempfile
from decimal import Decimal
from pathlib import Path

import pytest

from conftest import ROOT, read
from services import proposal_import as pi
from test_proposal_endpoint import ADD, client_for

EDGE = next((p for p in (Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
                         Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe")) if p.is_file()), None)
pytestmark = pytest.mark.skipif(EDGE is None, reason="Microsoft Edge is not installed")

SCENARIO = r"""
<script>
(function () {
  "use strict";
  var ANSWERS = __ANSWERS__, log = [], calls = [], submitted = false, pagePrevented = null;
  var form = document.querySelector("[data-delivery-form]"), toasts = [], realToast = window.showToast;
  window.showToast = function (type, message) { toasts.push(type + "|" + message); if (realToast) { realToast(type, message); } };
  form.addEventListener("submit", function (e) { pagePrevented = e.defaultPrevented; if (!e.defaultPrevented) { submitted = true; } e.preventDefault(); });
  var previews = [];
  window.fetch = function (url, options) {
    if (/\/files\/preview$/.test(url)) {   // the viewer's page of a file not saved yet
      previews.push(options.body.get("file").name);
      return Promise.resolve(new Response("<!DOCTYPE html><p>preview</p>", { status: 200, headers: { "Content-Type": "text/html" } }));
    }
    var body = options.body, imported = body.getAll("imported"), results = [];
    calls.push({ url: url, files: body.getAll("files").map(function (f) { return f.name; }), imported: imported });
    body.getAll("files").forEach(function (file) {
      var answer = JSON.parse(JSON.stringify(ANSWERS[file.name]));
      if (imported.indexOf(answer.file_hash) >= 0) { answer = { file_name: file.name, file_hash: answer.file_hash, status: "skipped", message: "already imported, skipped", rows: [] }; }
      results.push(answer);
    });
    return Promise.resolve(new Response(JSON.stringify({ results: results }), { status: 200, headers: { "Content-Type": "application/json" } }));
  };
  function rows() { return Array.prototype.slice.call(form.querySelectorAll("[data-item-rows] [data-item-row]")); }
  function cells(row) { return Array.prototype.slice.call(row.querySelectorAll("[data-cell]")); }
  function snapshot(label) {
    log.push({
      step: label,
      rows: rows().map(function (row) {
        var c = cells(row);
        return { name: c[0].value, qty: c[1].value, unit: c[2].value, cost: c[3].value, aip: c[4].value,
                 klass: row.querySelector("[data-item-class]").value, tag: row.querySelector("[data-item-class-tag]").hidden ? "" : row.querySelector("[data-item-class-tag]").textContent,
                 total: row.querySelector("[data-item-total]").textContent, flagged: row.classList.contains("is-flagged"),
                 title: row.title || "", editable: c.every(function (x) { return !x.disabled && !x.readOnly; }) };
      }),
      count: form.querySelector("[data-item-count]").textContent,
      grand: form.querySelector("[data-items-total]").textContent,
      status: Array.prototype.map.call(form.querySelectorAll("[data-proposal-status] li"), function (li) { return li.className + "|" + li.textContent; }),
      supplier: form.querySelector("[name=supplier]").value, category: form.querySelector("[name=category]").value,
      imported: form.querySelector("[data-proposal-imported]").value,
      toasts: toasts.slice(),
      attached: Array.prototype.map.call(document.querySelector("[data-po-input]").files, function (f) { return f.name; }),
      listed: Array.prototype.map.call(document.querySelectorAll("[data-po-queue] .file-name"), function (s) { return s.textContent; }),
      emptyShown: !document.querySelector("[data-po-empty]").hidden,
      views: Array.prototype.map.call(document.querySelectorAll("[data-po-queue] a[data-file-view]"), function (a) {
        return a.className + "|" + a.getAttribute("data-file-name") + "|" + a.href.slice(0, 5); }),
      uploadBox: !!document.querySelector("[data-po-zone], .dropzone")
    });
  }
  function choose(names) {
    var input = form.querySelector("[data-proposal-files]"), transfer = new DataTransfer();
    names.forEach(function (name) { transfer.items.add(new File(["x"], name)); });
    input.files = transfer.files;
    input.dispatchEvent(new Event("change", { bubbles: true }));
  }
  function done() {
    var button = form.querySelector("[data-import-proposal]");
    return new Promise(function (resolve) {
      (function wait() { if (button.getAttribute("aria-busy") === "true") { setTimeout(wait, 20); } else { setTimeout(resolve, 20); } })();
    });
  }
  function editable() {
    return Array.prototype.filter.call(form.querySelectorAll("[data-item-rows] input, [data-item-rows] select, [data-item-rows] textarea"),
      function (x) { return x.type !== "hidden"; }).length;
  }

  snapshot("start");                                            // no rows: the empty hint, no Add Row, no suggestions
  log.push({ step: "controls", addRow: !!form.querySelector("[data-add-item]"), remove: !!form.querySelector("[data-remove-item]"),
             datalist: !!document.querySelector("datalist, [data-item-rows] [list]"),
             emptyHint: !form.querySelector("[data-items-empty]").hidden });
  form.querySelector("[name=supplier]").value = "Typed Supplier";
  form.querySelector("[name=category]").value = "Typed Category";
  form.querySelector("[name=expected_date]").value = "2027-03-01";   // so only the items are missing
  form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));   // Save with no items
  log.push({ step: "empty save", blocked: pagePrevented, submitted: submitted, toasts: toasts.slice() });
  toasts.length = 0; submitted = false;
  choose(["basic.docx"]);
  done().then(function () {
    snapshot("first import");
    log.push({ step: "read only", editable: editable(), emptyHint: !form.querySelector("[data-items-empty]").hidden,
               shown: Array.prototype.map.call(rows()[0].querySelectorAll("[data-show]"), function (s) { return s.textContent; }) });
    choose(["large.docx", "basic.docx"]);                       // a new proposal and the same one again
    return done();
  }).then(function () {
    snapshot("second import");
    var before = rows().length, last = rows()[before - 1];
    last.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));  // Enter adds nothing
    log.push({ step: "enter", before: before, after: rows().length, editable: editable() });
    var many = []; for (var i = 0; i < 11; i++) { many.push("p" + i + ".pdf"); }
    var before = calls.length;
    choose(many);
    return done().then(function () { snapshot("too many"); log.push({ step: "too many calls", value: calls.length - before }); });
  }).then(function () {
    choose(["broken.docx"]);                                    // could not be read: not attached
    return done().then(function () { snapshot("unreadable"); });
  }).then(function () {
    log.push({ step: "file controls", remove: document.querySelectorAll("[data-po-files] button").length });  // no X, no Undo
    document.querySelector("[data-po-queue] a.file-name").click();   // view basic.docx before saving
    return new Promise(function (resolve) { setTimeout(resolve, 300); }).then(function () {
      var viewer = document.getElementById("file-viewer"), frame = viewer && viewer.querySelector("[data-fv-body] iframe");
      log.push({ step: "viewed", open: !!(viewer && viewer.open), previews: previews.slice(),
                 name: viewer ? viewer.querySelector("[data-fv-name]").textContent : "",
                 frame: frame ? frame.getAttribute("src").slice(0, 5) : "", sandbox: frame ? frame.getAttribute("sandbox") : null,
                 download: viewer ? viewer.querySelector("[data-fv-download]").getAttribute("download") : "" });
      if (viewer && viewer.open) { viewer.close(); }
    });
  }).then(function () {
    log.push({ step: "calls", value: calls, submitted: submitted, url: location.href });
    var out = document.createElement("pre"); out.id = "test-results"; out.textContent = JSON.stringify(log);
    document.body.appendChild(out);
  }).catch(function (error) {
    var out = document.createElement("pre"); out.id = "test-results"; out.textContent = JSON.stringify([{ step: "error", value: String(error && error.stack || error) }]);
    document.body.appendChild(out);
  });
})();
</script>
"""


@pytest.fixture(scope="module")
def run(generated):
    import app as application
    client = client_for(application.app, "Procurement Officer")
    html = client.get(ADD).get_data(as_text=True)
    answers = {}
    for name in ("basic.docx", "large.docx"):
        result = pi.extract_procurement([(name, read(name))])[0]
        answers[name] = result
    answers["broken.docx"] = {"file_name": "broken.docx", "file_hash": "0" * 64, "status": "error",
                              "message": "the file could not be read.", "method": "", "rows": []}
    folder = Path(tempfile.mkdtemp(prefix="ccsfp-frontend-"))
    try:
        static = (ROOT / "static").as_uri()
        html = re.sub(r'(src|href)="/static/', lambda m: f'{m.group(1)}="{static}/', html)
        html = html.replace("</body>", SCENARIO.replace("__ANSWERS__", json.dumps(answers)) + "</body>")
        page = folder / "add_delivery.html"
        page.write_text(html, encoding="utf-8")
        output = subprocess.run(
            [str(EDGE), "--headless=new", "--disable-gpu", "--no-first-run", "--allow-file-access-from-files",
             f"--user-data-dir={folder / 'profile'}", "--virtual-time-budget=30000", "--dump-dom", page.as_uri()],
            capture_output=True, text=True, encoding="utf-8", timeout=120).stdout
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    found = re.search(r'<pre id="test-results">(.*?)</pre>', output, re.S)
    assert found, "the page did not finish the scenario:\n" + output[-2000:]
    import html as html_module
    log = json.loads(html_module.unescape(found.group(1)))
    assert log[0]["step"] != "error", log[0]["value"]
    return {entry["step"]: entry for entry in log}, answers


def step(run, name):
    return run[0][name]


def test_add_page_starts_empty_with_a_hint_and_no_edit_controls(run):
    start = step(run, "start")
    assert start["rows"] == [] and start["count"] == "0" and start["grand"] == ""
    controls = step(run, "controls")
    assert controls["emptyHint"] is True
    assert controls["addRow"] is False and controls["remove"] is False and controls["datalist"] is False


def test_saving_with_no_items_is_stopped_with_a_message(run):
    empty = step(run, "empty save")
    assert empty["blocked"] is True and empty["submitted"] is False
    assert empty["toasts"] == ["error|Import a proposal to add its items before saving."]


def test_imported_items_are_listed_as_text_that_cannot_be_edited(run):
    rows, basic = step(run, "first import")["rows"], run[1]["basic.docx"]["rows"]
    assert [r["name"] for r in rows] == [r["particulars"] for r in basic]
    assert [r["qty"] for r in rows] == [r["qty"] for r in basic]
    ro = step(run, "read only")
    assert ro["editable"] == 0 and ro["emptyHint"] is False
    assert ro["shown"][0] == basic[0]["particulars"] and ro["shown"][2] == basic[0]["unit"]


def test_values_category_and_aip_reach_the_row(run):
    rows, basic = step(run, "first import")["rows"], run[1]["basic.docx"]["rows"]
    first = rows[0]
    assert (first["unit"], first["cost"], first["aip"]) == (basic[0]["unit"], basic[0]["unit_cost"], basic[0]["aip_ref"])
    assert first["klass"] == first["tag"] == "MOOE"


def test_row_totals_grand_total_and_count(run):
    for label in ("first import", "second import"):
        state = step(run, label)
        expected = Decimal(0)
        for row in state["rows"]:
            if row["qty"] and row["cost"]:
                line = Decimal(row["qty"]) * Decimal(row["cost"])
                expected += line
                assert row["total"] == f"\u20b1{line:,.2f}", (label, row)
        assert state["grand"] == f"\u20b1{expected:,.2f}", label
        assert state["count"] == str(len(state["rows"])), label


def test_duplicate_is_skipped_and_new_proposal_added(run):
    state = step(run, "second import")
    first = len(step(run, "first import")["rows"])
    assert len(state["rows"]) == first + 40  # the 40 of the large proposal; the basic one again adds nothing
    assert any(s.startswith("is-skipped|basic.docx: already imported, skipped") for s in state["status"])
    assert any(s.startswith("is-check|large.docx: 1 row to check") for s in state["status"])
    assert not any("added" in s for s in state["status"])  # what was added is in the pop-up, not the list
    assert state["toasts"][-1] == "success|Added 40 items from \u201clarge.docx\u201d."
    hashes = state["imported"].split(",")
    assert hashes == [run[1]["basic.docx"]["file_hash"], run[1]["large.docx"]["file_hash"]]
    calls = step(run, "calls")["value"]
    assert calls[1]["imported"] == [run[1]["basic.docx"]["file_hash"]]  # the browser told the server what it has


def test_row_to_check_is_flagged(run):
    flagged = [r for r in step(run, "second import")["rows"] if r["flagged"]]
    assert len(flagged) == 1 and "Qty \u00d7 Unit Cost" in flagged[0]["title"]


def test_enter_adds_no_row(run):
    enter = step(run, "enter")
    assert enter["after"] == enter["before"] and enter["editable"] == 0


def test_supplier_and_category_unchanged_and_nothing_submitted(run):
    for label in ("first import", "second import"):
        assert step(run, label)["supplier"] == "Typed Supplier" and step(run, label)["category"] == "Typed Category"
    calls = step(run, "calls")
    assert all(call["url"] == "/procurement-officer/delivery-monitoring/items/proposal" for call in calls["value"])
    assert len(calls["value"]) == 3 and calls["submitted"] is False and calls["url"].endswith("add_delivery.html")


def test_too_many_files_are_refused_in_the_browser(run):
    assert step(run, "too many calls")["value"] == 0
    assert step(run, "too many")["status"] == ["is-error|Choose at most 10 files at a time."]


# ------------------------------------------------------------------ Purchase Order Information: the imported proposals
def test_no_upload_box_only_the_list_of_proposals(run):
    start = step(run, "start")
    assert start["uploadBox"] is False and start["emptyShown"] is True and start["attached"] == []


def test_each_proposal_read_is_attached_once(run):
    assert step(run, "first import")["attached"] == ["basic.docx"]
    second = step(run, "second import")  # large is new; basic again is skipped and not attached twice
    assert second["attached"] == ["basic.docx", "large.docx"] == second["listed"]
    assert second["emptyShown"] is False


def test_unreadable_and_refused_files_are_not_attached(run):
    assert step(run, "too many")["attached"] == ["basic.docx", "large.docx"]
    assert step(run, "unreadable")["attached"] == ["basic.docx", "large.docx"]


def test_imported_files_cannot_be_removed(run):
    assert step(run, "file controls")["remove"] == 0
    assert step(run, "unreadable")["attached"] == ["basic.docx", "large.docx"]  # both stay to be saved


def test_unsaved_files_open_in_the_file_viewer(run):
    assert step(run, "second import")["views"] == ["file-name|basic.docx|blob:", "view-btn btn-icon|basic.docx|blob:",
                                                    "file-name|large.docx|blob:", "view-btn btn-icon|large.docx|blob:"]
    viewed = step(run, "viewed")
    assert viewed["open"] is True and viewed["name"] == "basic.docx" and viewed["previews"] == ["basic.docx"]
    assert viewed["frame"] == "blob:" and viewed["sandbox"] == ""  # the server's page, nothing in it can run
    assert viewed["download"] == "basic.docx"


def test_a_clean_import_shows_only_a_success_pop_up(run):
    state = step(run, "first import")
    assert state["status"] == []  # nothing needs attention, so the list stays empty
    assert state["toasts"] == ["success|Added 4 items from \u201cbasic.docx\u201d."]
