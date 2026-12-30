/* Scheduling: the Date Equivalent of each row is today plus its interval, as services/lab_custodian/asset_maintenance.py counts it. */
(function () {
    "use strict";
    var table = document.querySelector("[data-scheduling]");
    if (!table) return;
    var from = table.dataset.today.split("-").map(Number);

    function equivalent(count, weeks) {
        if (weeks) return new Date(Date.UTC(from[0], from[1] - 1, from[2] + count * 7));
        // The last day of a shorter month: Jan 31 + 1 month is Feb 28.
        var last = new Date(Date.UTC(from[0], from[1] + count, 0)).getUTCDate();
        return new Date(Date.UTC(from[0], from[1] - 1 + count, Math.min(from[2], last)));
    }
    function show(row) {
        var length = row.querySelector("[data-length]"), count = Number(length.value);
        var good = length.value !== "" && Number.isInteger(count) && count >= 1 && count <= Number(length.max);
        row.querySelector("[data-equivalent]").textContent = good
            ? equivalent(count, row.querySelector("[data-unit]").value === "weeks").toLocaleDateString("en-US", { timeZone: "UTC", month: "short", day: "numeric", year: "numeric" })
            : "\u2014";
    }
    function all() { Array.prototype.forEach.call(table.tBodies[0].rows, show); }
    ["input", "change"].forEach(function (type) {
        table.addEventListener(type, function (event) {
            var row = event.target.closest("tr");
            if (row && row.querySelector("[data-length]")) show(row);
        });
    });
    window.addEventListener("pageshow", all);
    all();
})();
