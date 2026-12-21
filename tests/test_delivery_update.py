"""Update delivery: the Delivered figure of each item is typed in the Items List (the new total delivered), and the
difference is the delivery. Rules on the server (parse_delivery), the page, and the page in headless Microsoft Edge.

Leaves nothing in the database: the page tests only read, and the browser test opens a saved copy of the page."""

import json
import re
import shutil
import subprocess
import tempfile
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from werkzeug.datastructures import MultiDict

from conftest import ROOT
from test_proposal_endpoint import client_for

EDGE = next((p for p in (Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
                         Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe")) if p.exists()), None)


def _item(item_id, name, quantity, delivered, unit="pc"):
    return SimpleNamespace(item_id=item_id, item_name=name, quantity=quantity, delivered_quantity=delivered, unit=unit,
                           is_delivered=delivered == quantity, remaining_quantity=quantity - delivered)


RECORD = SimpleNamespace(items=[_item(1, "Lunch (Day 1)", 35, 0, "Pax"), _item(2, "Lunch (Day 2)", 35, 10, "Pax"),
                                _item(3, "Bond paper", 5, 5, "ream")])


def parse(**delivered):
    from services import delivery as rules
    form = MultiDict([("tx_date", date.today().isoformat()), ("tx_office", "Supply Office")]
                     + [(f"tx_delivered_{key}", value) for key, value in delivered.items()])
    return rules.parse_delivery(form, RECORD)


# ------------------------------------------------------------------ the rule
def test_the_new_total_minus_what_was_delivered_is_the_delivery():
    values, delivery, errors = parse(i1="20", i2="35")
    assert errors == []
    assert [(item.item_name, quantity) for item, quantity in delivery["items"]] == [("Lunch (Day 1)", 20), ("Lunch (Day 2)", 25)]
    assert values["quantities"] == {"i1": "20", "i2": "35"}  # refills the fields


def test_an_item_left_as_it_is_is_not_part_of_the_delivery():
    _, delivery, errors = parse(i1="0", i2="12")
    assert errors == [] and [(item.item_id, quantity) for item, quantity in delivery["items"]] == [(2, 2)]
    _, delivery, errors = parse(i1="", i2="15")  # an emptied field counts as unchanged
    assert errors == [] and [(item.item_id, quantity) for item, quantity in delivery["items"]] == [(2, 5)]


def test_nothing_changed_is_refused():
    assert parse(i1="0", i2="10")[2] == ["Enter the new Delivered quantity of at least one item."]


def test_lower_than_delivered_more_than_ordered_or_not_a_number_is_refused():
    errors = parse(i1="36", i2="9")[2]
    assert errors == ["“Lunch (Day 1)”: Delivered cannot be more than the 35 Pax ordered.",
                      "“Lunch (Day 2)”: 10 Pax already delivered, so Delivered cannot be lower. "
                      "To correct a delivery, reverse it in the Transaction History."]
    assert parse(i1="2.5")[2] == ["“Lunch (Day 1)”: enter the Delivered quantity as a whole number."]


def test_a_fully_delivered_item_cannot_be_changed():
    _, delivery, errors = parse(i3="6")  # no field is shown for it; a posted one is ignored
    assert errors == ["Enter the new Delivered quantity of at least one item."]


# ------------------------------------------------------------------ the page
@pytest.fixture(scope="module")
def page():
    import app as application  # noqa: F811
    from database.models import DeliveryRecord
    with application.app.app_context():
        record = next((r for r in DeliveryRecord.query.filter_by(is_deleted=False).all() if r.status != "DELIVERED"), None)
        if record is None:
            pytest.skip("no delivery record still to be delivered")
        record_id = record.record_id
        open_items = [(f"i{i.item_id}", i.delivered_quantity, i.quantity) for i in record.items if not i.is_delivered]
    html = client_for(application.app, "Procurement Officer").get(
        f"/procurement-officer/delivery-monitoring/records/{record_id}/update").get_data(as_text=True)
    return html, open_items, record_id


def test_the_delivered_column_is_where_the_delivery_is_typed(page):
    html, open_items = page[:2]
    for key, delivered, ordered in open_items:
        field = re.search(rf'<input type="number" name="tx_delivered_{key}" value="(\d+)"\s+min="(\d+)" max="(\d+)"', html)
        assert field and field.groups() == (str(delivered), str(delivered), str(ordered))
    assert "Items Delivered" not in html and "tx_item" not in html and "data-tx-open" not in html  # no separate picker
    assert "Type the new" not in html  # no hint above the list


SCENARIO = r"""
<script>
(function () {
  "use strict";
  var log = {}, form = document.querySelector("[data-delivery-form]");
  form.addEventListener("submit", function (e) { e.preventDefault(); });
  var inputs = Array.prototype.slice.call(form.querySelectorAll("[data-tx-delivered]")), first = inputs[0];
  function row(input) {
    var line = input.closest("[data-sheet-item]");
    return { remaining: line.querySelector("[data-item-remaining]").textContent, percent: line.querySelector("[data-item-percent]").textContent,
             invalid: input.classList.contains("is-invalid"), changed: input.closest("td").classList.contains("is-changed"),
             message: input.validationMessage };
  }
  function valid() { return inputs.every(function (input) { return input.checkValidity(); }); }
  function type(value) { first.value = value; first.dispatchEvent(new Event("input", { bubbles: true })); }
  setTimeout(function () {
    var before = Number(first.getAttribute("data-before")), ordered = Number(first.getAttribute("data-ordered"));
    log.focused = document.activeElement === first;
    log.start = row(first);
    log.startValid = valid();
    type(String(ordered));
    log.full = row(first);
    log.fullValid = valid();
    type(String(ordered + 1));
    log.over = row(first);
    log.help = form.querySelector("[data-tx-help]").textContent;
    if (before > 0) { type(String(before - 1)); log.under = row(first); }
    first.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    log.enterMoves = inputs.length > 1 ? document.activeElement === inputs[1] : true;
    log.before = before; log.ordered = ordered;
    type(String(ordered));                                     // a valid delivery, but no proof attached
    form.querySelector("[name=tx_office]").value = "Supply Office";
    form.requestSubmit();
    var zone = form.querySelector("[data-proof-zone]");
    log.noProof = { error: form.querySelector("[data-proof-error]").textContent, missing: zone.classList.contains("is-missing"),
                    required: form.querySelector("[data-proof-input]").required };
    var out = document.createElement("pre"); out.id = "test-results"; out.textContent = JSON.stringify(log);
    document.body.appendChild(out);
  }, 200);
})();
</script>
"""


@pytest.mark.skipif(EDGE is None, reason="Microsoft Edge is not installed")
def test_typing_moves_remaining_and_progress_in_the_browser(page):
    html = page[0]
    folder = Path(tempfile.mkdtemp(prefix="ccsfp-update-"))
    try:
        static = (ROOT / "static").as_uri()
        html = re.sub(r'(src|href)="/static/', lambda m: f'{m.group(1)}="{static}/', html)
        target = folder / "update.html"
        target.write_text(html.replace("</body>", SCENARIO + "</body>"), encoding="utf-8")
        output = subprocess.run(
            [str(EDGE), "--headless=new", "--disable-gpu", "--no-first-run", "--allow-file-access-from-files",
             f"--user-data-dir={folder / 'profile'}", "--virtual-time-budget=5000", "--dump-dom", target.as_uri()],
            capture_output=True, text=True, encoding="utf-8", timeout=120).stdout
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    found = re.search(r'<pre id="test-results">(.*?)</pre>', output, re.S)
    assert found, output[-2000:]
    import html as html_module
    log = json.loads(html_module.unescape(found.group(1)))
    assert log["focused"] is True  # the page opens on the first Delivered field
    assert log["startValid"] is False and log["start"]["message"] == "Enter the new Delivered quantity of at least one item."
    assert log["full"] == {"remaining": "0", "percent": "100%", "invalid": False, "changed": True, "message": ""}
    assert log["fullValid"] is True
    assert log["over"]["invalid"] is True and "cannot be more than" in log["help"]
    assert log["over"]["remaining"] == f"{log['ordered'] - log['before']:,}"  # a refused figure moves nothing
    if "under" in log:
        assert log["under"]["invalid"] is True
    assert log["enterMoves"] is True
    assert log["noProof"] == {"error": "Attach the proof of delivery.", "missing": True, "required": True}


def test_proof_of_delivery_uses_the_large_dropzone(page):
    html = page[0]
    zone = html.split('class="dropzone proof-zone"', 1)[1].split("</label>", 1)[0]
    assert "<strong>Drag and drop</strong> the proof of delivery here" in zone and "browse your device" in zone
    assert re.search(r'dropzone-hint" id="proof-hint">PDF, PNG, JPG(, JPEG)? &middot; up to \d+ MB &middot; one file', zone)
    assert 'data-proof-file hidden' in html and 'data-proof-clear' in html and 'name="tx_proof"' in html


def test_a_delivery_without_proof_is_refused(page):
    import app as application
    from database.connection import db
    from sqlalchemy import text
    _, open_items, record_id = page
    key, before, ordered = open_items[0]
    client = client_for(application.app, "Procurement Officer")
    html = client.get(f"/procurement-officer/delivery-monitoring/records/{record_id}/update").get_data(as_text=True)
    form = {"csrf_token": re.search(r'name="csrf_token" value="([^"]+)"', html).group(1),
            "version": re.search(r'name="version" value="([^"]+)"', html).group(1),
            "tx_date": date.today().isoformat(), "tx_office": "Supply Office", f"tx_delivered_{key}": str(ordered)}
    def count():
        with application.app.app_context():
            return db.session.execute(text("select count(*) from delivery_transactions")).scalar()
    before_count = count()
    response = client.post(f"/procurement-officer/delivery-monitoring/records/{record_id}/update", data=form,
                           content_type="multipart/form-data")
    assert response.status_code == 400 and "Attach the proof of delivery." in response.get_data(as_text=True)
    assert count() == before_count  # nothing saved


def test_the_list_opens_update_delivery_with_the_delivery_icon():
    import app as application
    html = client_for(application.app, "Procurement Officer").get("/procurement-officer/delivery-monitoring").get_data(as_text=True)
    actions = re.findall(r'<(?:a|button)[^>]*aria-label="Update delivery of [^"]+">(.*?)</(?:a|button)>', html, re.S)
    if not actions:
        pytest.skip("no delivery record in the list")
    assert all('d="M21 8 12 3 3 8v8l9 5 9-5zM3 8l9 5 9-5M12 13v8"' in a for a in actions)  # package-check, not edit
