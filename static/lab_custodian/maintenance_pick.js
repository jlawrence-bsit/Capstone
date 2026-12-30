/* The PCs of a new laboratory (laboratory_add.html): ticks stay while the list is searched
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
