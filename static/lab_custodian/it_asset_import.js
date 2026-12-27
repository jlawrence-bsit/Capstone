/* An import's preview: the Condition is typed in place and sent with Confirm. (Its filters: static/js/table_filter.js.) */
(function () {
    "use strict";

    var table = document.querySelector("[data-import-rows]");
    if (!table) return;

    // ---------------------------------------------------------------- the Condition (the preview only)
    var sent = document.querySelector("[data-import-edits]");
    if (!sent) return;
    var edits = {};
    var cells = Array.prototype.slice.call(table.querySelectorAll("[data-edit]"));

    // What is typed goes with the form; what is as it was opened does not.
    var note = function (cell) {
        var value = cell.value.trim(), saved = cell.dataset.saved, at = cell.dataset.at, was = cell.parentNode.querySelector("[data-was]");
        edits[at] = edits[at] || {};
        if (value === cell.defaultValue) delete edits[at][cell.dataset.edit]; else edits[at][cell.dataset.edit] = value;
        if (!Object.keys(edits[at]).length) delete edits[at];
        sent.value = Object.keys(edits).length ? JSON.stringify(edits) : "";

        // Its note: the saved condition it would replace, or that the value shown is the saved one.
        var replaces = !!saved && !!value && value !== saved;
        var kept = !!saved && value === saved && (cell.hasAttribute("data-carried") || value !== cell.defaultValue);
        cell.closest("td").classList.toggle("is-changed", replaces);
        if (was) was.remove();
        if (replaces || kept) {
            was = document.createElement("span");
            was.className = "import-change";
            was.setAttribute("data-was", "");
            was.textContent = replaces ? "Previous record: " + saved : "From previous record";
            cell.parentNode.appendChild(was);
        }
    };
    table.addEventListener("input", function (event) {
        var cell = event.target.closest("[data-edit]");
        if (cell) note(cell);
    });
    // A click anywhere in the table cell goes to its field.
    table.addEventListener("click", function (event) {
        var around = event.target.closest("td"), cell = around && around.querySelector("[data-edit]");
        if (cell && event.target !== cell && !String(window.getSelection())) cell.focus();
    });
    // An emptied cell gets the saved condition back: a blank never erases it.
    table.addEventListener("focusout", function (event) {
        var cell = event.target.closest("[data-edit]");
        if (!cell || cell.value.trim() || !cell.dataset.saved) return;
        cell.value = cell.dataset.saved;
        note(cell);
    });
    // Enter goes to the same column of the next row. Escape undoes the cell.
    table.addEventListener("keydown", function (event) {
        var cell = event.target.closest("[data-edit]");
        if (!cell || event.isComposing) return;
        if (event.key === "Escape") {
            cell.value = cell.defaultValue;
            note(cell);
        } else if (event.key === "Enter") {
            event.preventDefault();
            var next = cells.slice(cells.indexOf(cell) + 1).find(function (other) {
                return other.dataset.edit === cell.dataset.edit && !other.closest("tr").hidden;
            });
            if (next) next.focus(); else cell.blur();
        }
    });
})();
