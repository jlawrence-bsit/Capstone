/* The items of a maintenance schedule: ticks stay while the list is searched or filtered (static/js/table_filter.js).
   The box in the heading ticks only the rows that are shown. */
(function () {
    "use strict";
    var table = document.querySelector("[data-pick-table]");
    if (!table) return;
    var all = table.querySelector("[data-pick-all]"), count = document.querySelector("[data-pick-count]");
    var boxes = Array.prototype.slice.call(table.querySelectorAll("input[name=asset]"));

    function shown() { return boxes.filter(function (box) { return !box.closest("tr").hidden; }); }
    function refresh() {
        var rows = shown(), ticked = rows.filter(function (box) { return box.checked; }).length;
        boxes.forEach(function (box) { box.closest("tr").classList.toggle("is-selected", box.checked); });
        all.checked = ticked > 0 && ticked === rows.length;
        all.indeterminate = ticked > 0 && ticked < rows.length;
        count.textContent = boxes.filter(function (box) { return box.checked; }).length.toLocaleString("en-US") + " selected";
    }
    table.addEventListener("change", function (event) {
        if (event.target === all) shown().forEach(function (box) { box.checked = all.checked; });
        refresh();
    });
    // Another filter shows other rows: what "all" stands for changes.
    new MutationObserver(refresh).observe(table.tBodies[0], { subtree: true, attributes: true, attributeFilter: ["hidden"] });
    window.addEventListener("pageshow", refresh);
    refresh();
})();
