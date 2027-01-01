/* Select boxes for lists: <form data-bulk-form> holds the action buttons; row boxes are input[data-bulk-item]
   with form="<that form's id>", and [data-bulk-all] ticks every row on the page.
   [data-bulk-idle] shows while nothing is ticked, [data-bulk-active] while something is; [data-bulk-clear] unticks all.
   Everything is looked up on each event, so it keeps working when the list is reloaded in place.
   A button's data-bulk-confirm / -title / -label is handed to the shared confirm dialog ({records} = what is ticked). */
(function () {
    "use strict";

    function boxes() { return Array.prototype.slice.call(document.querySelectorAll("input[data-bulk-item]")); }

    function refresh() {
        var form = document.querySelector("[data-bulk-form]");
        if (!form) return;
        var all = boxes();
        var picked = all.filter(function (box) { return box.checked; }).length;

        var shown = all.filter(function (box) { return !box.closest("tr").hidden; }).length;

        all.forEach(function (box) { box.closest("tr").classList.toggle("is-selected", box.checked); });
        document.querySelectorAll("[data-bulk-all]").forEach(function (box) {
            box.checked = picked > 0 && picked >= shown;
            box.indeterminate = picked > 0 && picked < shown;
        });
        var count = form.querySelector("[data-bulk-count]");
        count.textContent = picked ? picked + " selected" : count.getAttribute("data-bulk-idle-text");
        form.classList.toggle("is-active", picked > 0);
        form.querySelectorAll("[data-bulk-active]").forEach(function (part) { part.hidden = !picked; });
        form.querySelectorAll("[data-bulk-idle]").forEach(function (part) { part.hidden = picked > 0; });
    }

    document.addEventListener("change", function (event) {
        if (event.target.matches("[data-bulk-all]")) {
            var on = event.target.checked;
            boxes().forEach(function (box) { box.checked = on && !box.closest("tr").hidden; });  // not the rows a filter hides
        } else if (!event.target.matches("[data-bulk-item]")) {
            return;
        }
        refresh();
    });

    document.addEventListener("click", function (event) {
        if (!event.target.closest("[data-bulk-clear]")) return;
        boxes().forEach(function (box) { box.checked = false; });
        refresh();
        var first = document.querySelector("[data-bulk-all]");
        if (first) first.focus();
    });

    // Runs before the submit event, so the dialog shows the text of the button that was pressed.
    document.addEventListener("click", function (event) {
        var button = event.target.closest("[data-bulk-confirm]");
        if (!button || !button.form) return;
        var n = boxes().filter(function (box) { return box.checked; }).length;
        var records = n === 1 ? "The selected record" : "The " + n + " selected records";
        button.form.setAttribute("data-confirm", button.getAttribute("data-bulk-confirm").replace("{records}", records));
        button.form.setAttribute("data-confirm-title", button.getAttribute("data-bulk-title"));
        button.form.setAttribute("data-confirm-label", button.getAttribute("data-bulk-label"));
    });

    // The browser may bring back ticked boxes after Back or a reload.
    window.addEventListener("pageshow", refresh);
    refresh();
})();
