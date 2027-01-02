/* Record Maintenance of a notification with several items (form[data-record-each]): Mark as Done saves that item alone and the page stays, so
   what is typed for the other items is kept. Enter in an item's field saves that item. Components opens those of a PC under its row; they are saved with it. */
(function () {
    "use strict";
    var form = document.querySelector("form[data-record-each]");
    if (!form) return;
    var rows = Array.prototype.slice.call(form.querySelectorAll("[data-record-table] tbody tr"));
    var count = form.querySelector("[data-done-count]"), failed = "Unable to save. Nothing was changed. Please try again.";

    function counted() {
        var done = rows.filter(function (row) { return row.hasAttribute("data-done"); }).length;
        count.textContent = done.toLocaleString("en-US") + " of " + rows.length.toLocaleString("en-US") + " done";
    }
    function finish(row, answer) {
        var pill = document.createElement("span"), button = row.querySelector("button[name=only]"), held = document.activeElement === button;
        pill.className = "pill mt-pill is-ok";
        pill.textContent = "Done";
        row.setAttribute("data-done", "");
        row.querySelector("[data-next-due]").innerHTML = answer.next_due;
        button.replaceWith(pill);
        var more = row.querySelector("[data-parts-open]"), under = partsOf(row);
        if (more) more.remove();
        if (under) under.remove();
        counted();
        var next = rows.slice(rows.indexOf(row) + 1).find(function (r) { return !r.hasAttribute("data-done") && r.offsetParent; });
        if (next && (held || document.activeElement === document.body)) next.querySelector("input").focus();
    }
    function partsOf(row) { var next = row.nextElementSibling; return next && next.hasAttribute("data-parts-of") ? next : null; }
    function toggle(button) {
        var row = button.closest("tr"), under = partsOf(row);
        if (under) {
            under.hidden = !under.hidden;
            button.setAttribute("aria-expanded", String(!under.hidden));
            return;
        }
        button.disabled = true;
        fetch(button.getAttribute("data-parts-open"), { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } })
            .then(function (response) { if (!response.ok) throw new Error(); return response.text(); })
            .then(function (html) {
                under = document.createElement("tr");
                under.className = "row-content mt-parts";  // it goes with the row above it (js/table_pages.js)
                under.setAttribute("data-parts-of", "");
                var cell = under.insertCell();
                cell.colSpan = row.cells.length;
                cell.innerHTML = html;
                row.after(under);
                window.enhanceSelectMenus(under);
                button.setAttribute("aria-expanded", "true");
            })
            .catch(function () { window.showToast("error", "Unable to open the components. Please try again."); })
            .then(function () { button.disabled = false; });
    }
    form.addEventListener("click", function (event) {
        var button = event.target.closest("[data-parts-open]");
        if (button) toggle(button);
    });
    function save(button) {
        var row = button.closest("tr"), under = partsOf(row), inputs = row.querySelectorAll("input"), data = new FormData(form);
        var condition = row.querySelector('input[name^="condition_"]'), missing = !condition.value.trim();
        condition.removeAttribute("aria-invalid");
        if (missing) {
            condition.setAttribute("aria-invalid", "true");
            condition.focus();
            window.showToast("warning", "Enter the condition after the maintenance.");
            return;
        }
        var issue = under && Array.prototype.find.call(under.querySelectorAll("[data-part-issue] input[required]:not(:disabled)"), function (input) { return !input.value.trim(); });
        if (issue) {
            under.hidden = false;
            issue.focus();
            window.showToast("warning", "State the issue of the component that is not working.");
            return;
        }
        data.set("only", button.value);
        button.disabled = true;
        button.textContent = "Saving...";
        inputs.forEach(function (input) { input.disabled = true; });
        fetch(form.action, { method: "POST", body: data, credentials: "same-origin", headers: { "X-Requested-With": "fetch" } })
            .then(function (response) { return response.json(); })
            .then(function (answer) { if (answer.error || !answer.next_due) throw new Error(answer.error || failed); finish(row, answer); })
            .catch(function (error) {
                button.disabled = false;
                button.textContent = "Mark as Done";
                inputs.forEach(function (input) { input.disabled = false; });
                window.showToast("error", error instanceof SyntaxError || error instanceof TypeError ? failed : error.message);
            });
    }
    form.addEventListener("submit", function (event) {
        event.preventDefault();
        var button = event.submitter;
        if (!button || button.name !== "only") {  // Enter in a field
            var row = document.activeElement && document.activeElement.closest("[data-record-table] tbody tr");
            if (row && row.hasAttribute("data-parts-of")) row = row.previousElementSibling;
            button = row && row.querySelector("button[name=only]");
        }
        if (button && !button.disabled) save(button);
    });
    counted();
})();
