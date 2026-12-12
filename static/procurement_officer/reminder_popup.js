/* Pops a due proposal reminder up on screen and keeps it there until the officer acknowledges it. */
(function () {
    "use strict";

    var dialog = document.getElementById("reminder-dialog");
    if (!dialog || typeof dialog.showModal !== "function") return;

    var dueUrl = dialog.getAttribute("data-due-url");
    var ackUrl = dialog.getAttribute("data-ack-url");
    var csrf = dialog.getAttribute("data-csrf");
    var titleEl = document.getElementById("reminder-title");
    var messageEl = document.getElementById("reminder-message");
    var countEl = document.getElementById("reminder-count");
    var dismissBtn = document.getElementById("reminder-dismiss");
    var openLink = document.getElementById("reminder-open");
    var INTERVAL = 60000;
    var current = null;
    var checking = false;

    function acknowledge(id) {
        // keepalive lets the request finish even when the click navigates to the event page
        return fetch(ackUrl.replace(/\/0\/acknowledge$/, "/" + id + "/acknowledge"), {
            method: "POST",
            credentials: "same-origin",
            keepalive: true,
            headers: { "X-CSRFToken": csrf, "Accept": "application/json" }
        }).catch(function () {});
    }

    function show(list) {
        current = list[0];
        titleEl.textContent = current.title;
        messageEl.textContent = current.message;
        openLink.href = current.url;

        if (list.length > 1) {
            countEl.textContent = "1 of " + list.length + " reminders";
            countEl.hidden = false;
        } else {
            countEl.hidden = true;
        }

        dialog.showModal();
        dismissBtn.focus();
    }

    function check() {
        // Do not stack on top of a confirmation or the logout prompt.
        if (checking || dialog.open || document.querySelector("dialog[open]")) return;
        checking = true;

        fetch(dueUrl, { credentials: "same-origin", cache: "no-store", headers: { "Accept": "application/json" } })
            .then(function (response) { return response.ok ? response.json() : null; })
            .then(function (data) {
                if (data && data.reminders && data.reminders.length && !dialog.open) show(data.reminders);
            })
            .catch(function () {})
            .then(function () { checking = false; });
    }

    // A reminder is an instruction to act: Escape does not dismiss it, only an explicit choice does.
    dialog.addEventListener("cancel", function (event) { event.preventDefault(); });

    dismissBtn.addEventListener("click", function () {
        var done = current;
        current = null;
        dialog.close();
        if (done) acknowledge(done.id).then(function () { window.setTimeout(check, 250); });
    });

    openLink.addEventListener("click", function () {
        if (current) acknowledge(current.id);
    });

    document.addEventListener("visibilitychange", function () { if (!document.hidden) check(); });
    window.setInterval(check, INTERVAL);
    window.setTimeout(check, 1200);
})();
