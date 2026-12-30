/* Date Equivalent of a maintenance schedule: today plus the interval, as services/lab_custodian/asset_maintenance.py counts it. Another
   date can be picked; a new interval counts it again. */
(function () {
    "use strict";
    var field = document.querySelector("[data-equivalent]");
    if (!field) return;
    var length = document.getElementById("ms-length"), unit = document.getElementById("ms-unit");
    var picker = field.querySelector("[data-date-single]"), picked = field.querySelector("[data-date-value]");

    function equivalent() {
        var count = Number(length.value);
        if (!Number.isInteger(count) || count < 1 || count > Number(length.max)) return "";
        var from = field.dataset.today.split("-").map(Number), day;
        if (unit.value === "weeks") day = new Date(Date.UTC(from[0], from[1] - 1, from[2] + count * 7));
        else {  // The last day of a shorter month: Jan 31 + 1 month is Feb 28.
            var last = new Date(Date.UTC(from[0], from[1] + count, 0)).getUTCDate();
            day = new Date(Date.UTC(from[0], from[1] - 1 + count, Math.min(from[2], last)));
        }
        return day.toISOString().slice(0, 10);
    }
    function show() {
        picker.setAttribute("data-expected", equivalent());
        picker.dispatchEvent(new Event("range-sync"));
    }
    function changed() { picked.value = ""; show(); }
    length.addEventListener("input", changed);
    unit.addEventListener("change", changed);
    window.addEventListener("pageshow", show);
    show();
})();

/* The items of a maintenance schedule, and the PCs of a new laboratory (laboratory_add.html): ticks stay while the list is searched
   or filtered (static/js/table_filter.js). The box in the heading ticks only the rows that are shown. With data-pick-most on the
   table no more than that many can be ticked: "all" stops there, and the other boxes are off until one is taken out. */
(function () {
    "use strict";
    var table = document.querySelector("[data-pick-table]");
    if (!table) return;
    var all = table.querySelector("[data-pick-all]"), count = document.querySelector("[data-pick-count]");
    var boxes = Array.prototype.slice.call(table.querySelectorAll("input[name=asset]"));

    var most = Number(table.getAttribute("data-pick-most")) || Infinity;

    function chosen() { return boxes.filter(function (box) { return box.checked; }).length; }
    function shown() { return boxes.filter(function (box) { return !box.closest("tr").hidden; }); }
    function refresh() {
        var rows = shown(), ticked = rows.filter(function (box) { return box.checked; }).length;
        boxes.forEach(function (box) { box.closest("tr").classList.toggle("is-selected", box.checked); });
        var total = chosen(), full = total >= most;
        boxes.forEach(function (box) { box.disabled = full && !box.checked; });
        all.checked = ticked > 0 && (ticked === rows.length || full);
        all.indeterminate = ticked > 0 && !all.checked;
        count.textContent = total.toLocaleString("en-US") + (most < Infinity ? " of " + most : "") + " selected";
    }
    table.addEventListener("change", function (event) {
        if (event.target === all) {
            var left = all.checked ? most - chosen() : 0;
            shown().forEach(function (box) {
                if (!all.checked) box.checked = false;
                else if (!box.checked && left > 0) { box.checked = true; left--; }
            });
        }
        refresh();
    });
    // Another filter shows other rows: what "all" stands for changes.
    new MutationObserver(refresh).observe(table.tBodies[0], { subtree: true, attributes: true, attributeFilter: ["hidden"] });
    window.addEventListener("pageshow", refresh);
    refresh();
})();
