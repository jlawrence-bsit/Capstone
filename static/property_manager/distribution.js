/* Supply Distribution: the item rows of the form, and what is still to request in the plan. */
(function () {
    "use strict";

    // ---------------------------------------------------------------- the items of a distribution
    var table = document.querySelector("[data-items]");
    if (table) {
        var body = table.tBodies[0], fresh = document.querySelector("[data-item-new]");
        var changed = function () { body.dispatchEvent(new Event("input", { bubbles: true })); };
        var add = function () {
            body.appendChild(fresh.content.cloneNode(true));
            changed();
            return body.lastElementChild;
        };
        document.querySelector("[data-item-add]").addEventListener("click", function () { add().querySelector("input").focus(); });
        body.addEventListener("click", function (event) {
            var button = event.target.closest("[data-item-remove]");
            if (!button) return;
            var row = button.closest("tr"), next = row.nextElementSibling || row.previousElementSibling;
            row.remove();
            if (!next) next = add();
            changed();
            next.querySelector("input").focus();
        });
        // An item of Common-Use Supplies brings its unit.
        var units = {};
        document.querySelectorAll("#sd-supplies option").forEach(function (option) {
            var name = option.value.toLowerCase();
            units[name] = name in units ? "" : option.dataset.unit;  // the same name in two units: it has to be typed
        });
        body.addEventListener("change", function (event) {
            if (event.target.name !== "item_name") return;
            var unit = event.target.closest("tr").querySelector('[name="item_unit"]'), known = units[event.target.value.trim().toLowerCase()];
            if (known && !unit.value.trim()) unit.value = known;
        });
        // Enter goes on to the next field; on the last one it adds an item.
        body.addEventListener("keydown", function (event) {
            if (event.key !== "Enter" || !event.target.matches("input") || event.isComposing) return;
            event.preventDefault();
            var fields = Array.from(body.querySelectorAll("input")), at = fields.indexOf(event.target);
            (fields[at + 1] || add().querySelector("input")).focus();
        });
    }

    // ---------------------------------------------------------------- the plan: quantity - in stock
    var plan = document.querySelector("[data-plan]");
    if (plan) {
        plan.addEventListener("input", function (event) {
            if (!event.target.matches("[data-plan-quantity]")) return;
            var row = event.target.closest("tr"), typed = event.target.value.replace(/,/g, "").trim();
            var short = Math.max(0, Math.round((Number(typed) - Number(row.dataset.stock)) * 100) / 100);
            row.querySelector("[data-plan-request]").textContent = typed && isFinite(short) ? short.toLocaleString("en-US") : "—";
        });
    }
})();
