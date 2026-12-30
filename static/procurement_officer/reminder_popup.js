/* Pops the due proposal reminders up on screen once per login (the server answers only the first request after
   signing in). When several are due they are shown one after another, and none comes back until the next login. */
(function () {
    "use strict";

    var dialog = document.getElementById("reminder-dialog");
    if (!dialog || typeof dialog.showModal !== "function") return;

    var dueUrl = dialog.getAttribute("data-due-url");
    var ackUrl = dialog.getAttribute("data-ack-url");
    var csrf = dialog.getAttribute("data-csrf");
    var titleEl = document.getElementById("reminder-title");
    var messageEl = document.getElementById("reminder-message");
    var countEl = document.getElementById("reminder-popup-count");
    var fields = {
        event_title: document.getElementById("reminder-event"),
        event_code: document.getElementById("reminder-code"),
        period: document.getElementById("reminder-period"),
        deadline: document.getElementById("reminder-deadline"),
        status: document.getElementById("reminder-status")
    };
    var dismissBtn = document.getElementById("reminder-dismiss");
    var openLink = document.getElementById("reminder-open");
    var queue = [];
    var total = 0;

    function acknowledge(id) {
        // keepalive lets the request finish even when the click navigates to the event page
        return fetch(ackUrl.replace(/\/0\/acknowledge$/, "/" + id + "/acknowledge"), {
            method: "POST",
            credentials: "same-origin",
            keepalive: true,
            headers: { "X-CSRFToken": csrf, "Accept": "application/json" }
        }).catch(function () {});
    }

    function showNext() {
        if (!queue.length) return;

        // Do not stack on top of a confirmation or the logout prompt: wait until it is closed.
        if (document.querySelector("dialog[open]")) {
            window.setTimeout(showNext, 500);
            return;
        }

        var current = queue[0];
        dialog.setAttribute("data-urgency", current.urgency || "upcoming");
        titleEl.textContent = current.heading;
        messageEl.textContent = current.body;
        Object.keys(fields).forEach(function (key) {
            if (fields[key]) fields[key].textContent = current[key] || "";
        });
        // Due today and overdue are the red chip, as in the lists.
        var due = current.urgency === "today" || current.urgency === "overdue";
        fields.status.className = due ? "due-today-tag" : "rpop-status";
        if (due) {
            var dot = document.createElement("span");
            dot.className = "due-today-dot";
            dot.setAttribute("aria-hidden", "true");
            fields.status.insertBefore(dot, fields.status.firstChild);
        }
        openLink.href = current.url;

        if (total > 1) {
            countEl.textContent = (total - queue.length + 1) + " of " + total;
            countEl.hidden = false;
        } else {
            countEl.hidden = true;
        }

        dialog.showModal();
        dialog.focus(); // keyboard users can Tab to the buttons; no focus ring on open
    }

    window.eventRemindersLeft = function () { return queue.length; }; // notification_popup.js waits for them

    // A reminder is an instruction to act: Escape does not dismiss it, only an explicit choice does.
    dialog.addEventListener("cancel", function (event) { event.preventDefault(); });

    dismissBtn.addEventListener("click", function () {
        var done = queue.shift();
        dialog.close();
        if (done) acknowledge(done.id);
        window.setTimeout(showNext, 250);
    });

    openLink.addEventListener("click", function () {
        // Opening the event counts as seen for every reminder in this pop-up.
        queue.forEach(function (item) { acknowledge(item.id); });
        queue = [];
    });

    // Asked at once. notification_popup.js waits for the answer, so the event reminders come first.
    window.eventRemindersReady = fetch(dueUrl, {
        credentials: "same-origin", cache: "no-store", headers: { "Accept": "application/json" }
    })
        .then(function (response) { return response.ok ? response.json() : null; })
        .then(function (data) {
            if (data && data.reminders && data.reminders.length) {
                queue = data.reminders.slice();
                window.eventRemindersShown = queue.map(function (item) { return item.id; });
                total = queue.length;
                showNext();
            }
        })
        .catch(function () {});
})();
