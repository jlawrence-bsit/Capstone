/* Inventory Report: the Condition and Remarks of an item are saved as soon as they are filled in (data-note), one save after the other. Enter goes
   to the same field of the next item, Shift+Enter starts a new line in Remarks. The form of the ticked items gives them all one condition. Save Report
   waits until what was typed is saved. */
(function () {
    "use strict";
    var FAILED = "Unable to save. Nothing was changed. Please try again.";
    var queue = Promise.resolve();

    function bulk() { return document.querySelector("form[data-inventory]"); }
    function say(text) { var at = document.querySelector("[data-note-status]"); if (at) at.textContent = text; }
    function noteOf(id, key) { return document.querySelector('[data-note="' + key + '"][data-asset="' + id + '"]'); }

    // What the items have now, also in a list that was reloaded meanwhile. A field being typed in keeps what is typed.
    function put(items, sent) {
        Object.keys(items || {}).forEach(function (id) {
            Object.keys(items[id]).forEach(function (key) {
                var field = noteOf(id, key);
                if (!field) return;
                var untouched = field.value === field.getAttribute("data-saved") || field.value === sent;
                field.setAttribute("data-saved", items[id][key]);
                if (untouched) field.value = items[id][key];
            });
        });
    }
    function send(data, sent) {
        var form = bulk();
        data.set("csrf_token", form.elements.csrf_token.value);
        return fetch(form.action, { method: "POST", body: data, credentials: "same-origin", keepalive: true, headers: { "X-Requested-With": "fetch" } })
            .then(function (response) { return response.json(); })
            .then(function (answer) {
                put(answer.items, sent);
                if (answer.error) throw new Error(answer.error);
                return answer;
            });
    }
    function told(error) {
        window.showToast("error", error instanceof SyntaxError || error instanceof TypeError ? FAILED : error.message);
    }
    function mark(field, state) {
        var cell = field.closest("td");
        cell.classList.remove("is-saved", "is-unsaved");
        if (!state) return;
        void cell.offsetWidth;  // the mark shows again for a second save
        cell.classList.add(state);
    }
    function save(field) {
        queue = queue.then(function () {
            var key = field.getAttribute("data-note"), id = field.getAttribute("data-asset"), value = field.value.trim();
            if (value === field.getAttribute("data-saved").trim()) { mark(field, ""); return; }
            var data = new FormData();
            data.set("asset", id);
            data.set(key, value);
            data.set("shown_" + key, field.getAttribute("data-saved"));
            return send(data, field.value).then(function () {
                mark(noteOf(id, key) || field, "is-saved");
                say("Saved");
            }).catch(function (error) { mark(noteOf(id, key) || field, "is-unsaved"); told(error); });
        });
    }

    document.addEventListener("change", function (event) {
        if (event.target.matches("[data-note]")) save(event.target);
    });
    document.addEventListener("keydown", function (event) {
        var field = event.target;
        if (event.key !== "Enter" || event.shiftKey || event.isComposing || event.defaultPrevented || !field.matches || !field.matches("[data-note]")) return;
        event.preventDefault();
        var all = Array.prototype.slice.call(document.querySelectorAll('[data-note="' + field.getAttribute("data-note") + '"]'));
        var next = all[all.indexOf(field) + 1];
        if (next) { next.focus(); next.select(); } else field.blur();
    });
    document.addEventListener("submit", function (event) {
        var form = event.target;
        if (!form.matches("form[data-inventory]")) return;
        event.preventDefault();
        var condition = form.elements.condition, button = form.querySelector("button[type=submit]"), data = new FormData();
        if (button.disabled) return;
        if (!condition.value.trim()) {
            condition.focus();
            window.showToast("warning", "Enter the condition of the selected items.");
            return;
        }
        var boxes = Array.prototype.filter.call(document.querySelectorAll("input[data-bulk-item]"), function (box) { return box.checked; });
        boxes.forEach(function (box) { data.append("asset", box.value); });
        data.set("condition", condition.value.trim());
        button.disabled = true;
        queue = queue.then(function () {
            return send(data).then(function () {
                window.showToast("success", boxes.length === 1 ? "Condition updated." : "Condition of " + boxes.length + " items updated.");
                condition.value = "";
                form.querySelector("[data-bulk-clear]").click();
            }).catch(told).then(function () { button.disabled = false; });
        });
    });
    // Save Report, once it was confirmed: what is still being saved comes first. When that fails the report is not saved.
    document.addEventListener("submit", function (event) {
        var form = event.target;
        if (!form.matches("form[data-store-report]") || form.getAttribute("data-confirmed") !== "1") return;
        event.preventDefault();
        event.stopPropagation();
        form.removeAttribute("data-confirmed");
        var button = form.querySelector("button[type=submit]");
        button.disabled = true;
        queue.then(function () {
            if (document.querySelector("td.is-unsaved")) {
                button.disabled = false;
                window.showToast("error", "An entry is not saved yet. Please check it, then save the report again.");
            } else form.submit();
        });
    }, true);
    window.addEventListener("pageshow", function () {
        var button = document.querySelector("form[data-store-report] button[type=submit]");
        if (button) button.disabled = false;
    });
    // Leaving while something typed is not saved yet.
    window.addEventListener("beforeunload", function (event) {
        var field = document.activeElement;
        if (field && field.matches("[data-note]") && field.value.trim() !== field.getAttribute("data-saved").trim()) event.preventDefault();
    });
})();
