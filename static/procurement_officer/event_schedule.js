/* Add Event / Event Details: live period + deadline calculation and the SMS reminder editor.
   The server recalculates everything; this only shows the result before saving. */
(function () {
    "use strict";

    var root = document.querySelector("[data-event-form]");
    if (!root) return;

    var form = root.closest("form");
    var startInput = document.getElementById("period-start-input");
    var endInput = document.getElementById("period-end-input");
    var leadInput = document.getElementById("lead-days");
    var dateInput = document.getElementById("deadline-date");
    var periodLabel = document.getElementById("period-label");
    var deadlineOut = document.getElementById("deadline-output");
    var rowsBox = document.getElementById("reminder-rows");
    var template = document.getElementById("reminder-template");
    var emptyNote = document.getElementById("reminder-empty");
    var countNote = document.getElementById("reminder-count");
    var reminderError = document.getElementById("reminder-error");
    var remindersBox = document.querySelector("[data-reminders]");
    var addButton = document.getElementById("add-reminder");
    var maxReminders = parseInt((document.querySelector("[data-reminders]") || root).getAttribute("data-max-reminders"), 10) || 20;
    var DAY = 86400000;

    function utc(y, m, d) { return new Date(Date.UTC(y, m, d)); }

    function fmt(date, withDay) {
        return date.toLocaleDateString("en-US", {
            timeZone: "UTC", month: "long", day: withDay === false ? undefined : "numeric", year: "numeric"
        });
    }

    function parseIso(value) {
        var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value || "");
        return m ? utc(+m[1], +m[2] - 1, +m[3]) : null;
    }

    function period() {
        var start = parseIso(startInput.value), last = parseIso(endInput.value);
        return start && last && last >= start ? { start: start, last: last } : null;
    }

    function shortDate(date) {
        return date.toLocaleDateString("en-US", { timeZone: "UTC", month: "short", day: "2-digit", year: "numeric" });
    }

    // Mirrors services/procurement_officer/event_schedule.py period_label.
    function periodText(p) {
        var a = p.start, b = p.last;
        var wholeMonths = a.getUTCDate() === 1 && utc(b.getUTCFullYear(), b.getUTCMonth() + 1, 0).getTime() === b.getTime();
        if (wholeMonths) {
            if (a.getUTCFullYear() === b.getUTCFullYear() && a.getUTCMonth() === b.getUTCMonth()) return fmt(a, false);
            var first = a.toLocaleDateString("en-US", { timeZone: "UTC", month: "long" });
            return a.getUTCFullYear() === b.getUTCFullYear() ? first + "–" + fmt(b, false)
                : fmt(a, false) + "–" + fmt(b, false);
        }
        return a.getTime() === b.getTime() ? shortDate(a) : shortDate(a) + " – " + shortDate(b);
    }

    function deadline() {
        var p = period();
        var lead = parseInt(leadInput.value, 10);
        if (!p || isNaN(lead) || lead < 0) return null;
        return new Date(p.start.getTime() - lead * DAY);
    }

    // ---- Event period: two-month range calendar -------------------------------------------------
    var trigger = document.getElementById("period-trigger");
    var triggerText = document.getElementById("period-trigger-text");
    var popover = document.getElementById("period-popover");
    var monthsBox = document.getElementById("cal-months");
    var stepNote = document.getElementById("cal-step");
    var summary = document.getElementById("cal-summary");
    var periodError = document.getElementById("period-error");
    var MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August",
        "September", "October", "November", "December"];
    var cal = { view: null, start: null, end: null, phase: "start", hover: null };

    function todayUtc() { var n = new Date(); return utc(n.getFullYear(), n.getMonth(), n.getDate()); }
    function firstOf(date) { return utc(date.getUTCFullYear(), date.getUTCMonth(), 1); }
    function addMonths(date, n) { return utc(date.getUTCFullYear(), date.getUTCMonth() + n, 1); }
    // An event covers one or two consecutive months: the last pickable day is the end of the month after the start.
    function latestEnd(start) { return utc(start.getUTCFullYear(), start.getUTCMonth() + 2, 0); }

    function setPeriodText() {
        var p = period();
        triggerText.textContent = p ? periodText(p) : triggerText.getAttribute("data-placeholder");
        trigger.classList.toggle("has-value", !!p);
    }

    function describe() {
        if (cal.start && cal.end) return shortDate(cal.start) + (cal.end > cal.start ? " – " + shortDate(cal.end) : "");
        if (cal.start) return shortDate(cal.start) + " – select the end date";
        return "No dates selected";
    }

    function drawMonth(first) {
        var wrap = document.createElement("div");
        wrap.className = "cal-month";
        var title = document.createElement("p");
        title.className = "cal-title";
        title.textContent = MONTH_NAMES[first.getUTCMonth()] + " " + first.getUTCFullYear();
        wrap.appendChild(title);

        var grid = document.createElement("div");
        grid.className = "cal-grid";
        ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"].forEach(function (d) {
            var h = document.createElement("span");
            h.className = "cal-dow"; h.textContent = d; grid.appendChild(h);
        });
        for (var pad = 0; pad < first.getUTCDay(); pad++) grid.appendChild(document.createElement("span"));

        var days = utc(first.getUTCFullYear(), first.getUTCMonth() + 1, 0).getUTCDate();
        var today = todayUtc().getTime();
        var rangeEnd = cal.end || (cal.phase === "end" ? cal.hover : null);
        for (var day = 1; day <= days; day++) {
            var date = utc(first.getUTCFullYear(), first.getUTCMonth(), day), t = date.getTime();
            var btn = document.createElement("button");
            btn.type = "button";
            btn.className = "cal-day";
            btn.textContent = day;
            btn.setAttribute("data-date", iso(date));
            btn.setAttribute("aria-label", fmt(date));
            if (t === today) btn.classList.add("is-today");
            if (cal.phase === "end" && cal.start && t > latestEnd(cal.start).getTime()) btn.disabled = true;
            if (cal.start && t === cal.start.getTime()) btn.classList.add("is-start");
            if (rangeEnd && cal.start && rangeEnd >= cal.start) {
                if (t === rangeEnd.getTime()) btn.classList.add("is-end");
                if (t > cal.start.getTime() && t < rangeEnd.getTime()) btn.classList.add("in-range");
            }
            grid.appendChild(btn);
        }
        wrap.appendChild(grid);
        return wrap;
    }

    function drawCalendar() {
        monthsBox.textContent = "";
        monthsBox.appendChild(drawMonth(cal.view));
        monthsBox.appendChild(drawMonth(addMonths(cal.view, 1)));
        stepNote.textContent = cal.phase === "end" ? "Select the end date" : "Select the start date";
        summary.textContent = describe();
    }

    function openCalendar() {
        var p = period();
        cal.start = p ? p.start : null;
        cal.end = p ? p.last : null;
        cal.phase = "start";
        cal.hover = null;
        cal.view = firstOf(p ? p.start : todayUtc());
        drawCalendar();
        popover.hidden = false;
        trigger.setAttribute("aria-expanded", "true");
    }

    function closeCalendar(returnFocus) {
        if (popover.hidden) return;
        popover.hidden = true;
        trigger.setAttribute("aria-expanded", "false");
        if (returnFocus) trigger.focus();
    }

    function commit(start, end) {
        startInput.value = iso(start);
        endInput.value = iso(end);
        periodError.hidden = true;
        trigger.classList.remove("is-invalid");
        setPeriodText();
        refresh();
    }

    function pick(date) {
        if (cal.phase === "start" || !cal.start || date < cal.start) {
            cal.start = date; cal.end = null; cal.phase = "end"; cal.hover = null;
            drawCalendar();
            return;
        }
        cal.end = date;
        commit(cal.start, cal.end);
        closeCalendar(true);
    }

    trigger.addEventListener("click", function () {
        if (popover.hidden) openCalendar(); else closeCalendar(false);
    });

    monthsBox.addEventListener("click", function (event) {
        var btn = event.target.closest(".cal-day");
        if (btn && !btn.disabled) pick(parseIso(btn.getAttribute("data-date")));
    });

    monthsBox.addEventListener("mouseover", function (event) {
        var btn = event.target.closest(".cal-day");
        if (!btn || cal.phase !== "end" || btn.disabled) return;
        var date = parseIso(btn.getAttribute("data-date"));
        if (cal.hover && cal.hover.getTime() === date.getTime()) return;
        cal.hover = date;
        drawCalendar();
    });

    popover.addEventListener("click", function (event) {
        if (event.target.closest("[data-cal-prev]")) { cal.view = addMonths(cal.view, -1); drawCalendar(); }
        if (event.target.closest("[data-cal-next]")) { cal.view = addMonths(cal.view, 1); drawCalendar(); }
        if (event.target.closest("[data-cal-clear]")) {
            cal.start = null; cal.end = null; cal.phase = "start"; cal.hover = null;
            startInput.value = ""; endInput.value = "";
            setPeriodText(); drawCalendar(); refresh();
        }
    });

    document.addEventListener("click", function (event) {
        // composedPath is fixed at dispatch time, so a day button re-rendered by this very click still counts as inside.
        var inside = event.composedPath().some(function (node) {
            return node.nodeType === 1 && node.hasAttribute("data-period-picker");
        });
        if (!popover.hidden && !inside) closeCalendar(false);
    });

    document.addEventListener("keydown", function (event) {
        if (event.key === "Escape" && !popover.hidden) closeCalendar(true);
    });

    setPeriodText();

    function timingOf(row) { return row.querySelector("[data-timing-input]").value; }

    function offsetOf(row) {
        var timing = timingOf(row);
        if (timing === "on") return 0;
        var n = parseInt(row.querySelector("input[name=reminder_days]").value, 10);
        if (isNaN(n) || n < 1) return null;
        return timing === "before" ? -n : n;
    }

    function iso(date) { return date.toISOString().slice(0, 10); }

    // Calendar equivalent of the lead time: shown/limited by the chosen period, never submitted.
    function syncDateFromDays() {
        var p = period();
        var minLead = parseInt(root.getAttribute("data-min-lead"), 10) || 0;
        var maxLead = parseInt(root.getAttribute("data-max-lead"), 10) || 365;
        dateInput.disabled = !p;
        if (!p) { dateInput.value = ""; dateInput.removeAttribute("min"); dateInput.removeAttribute("max"); return; }
        dateInput.max = iso(new Date(p.start.getTime() - minLead * DAY));
        dateInput.min = iso(new Date(p.start.getTime() - maxLead * DAY));
        var d = deadline();
        dateInput.value = d ? iso(d) : "";
        dateInput.setCustomValidity("");
    }

    function syncDaysFromDate() {
        var p = period();
        if (!p || !dateInput.value) { dateInput.setCustomValidity(""); return; }
        var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(dateInput.value);
        if (!m) return;
        var picked = utc(+m[1], +m[2] - 1, +m[3]);
        var days = Math.round((p.start.getTime() - picked.getTime()) / DAY);
        var minLead = parseInt(root.getAttribute("data-min-lead"), 10) || 0;
        var maxLead = parseInt(root.getAttribute("data-max-lead"), 10) || 365;
        if (days < minLead || days > maxLead) {
            dateInput.setCustomValidity("Choose a date " + minLead + " to " + maxLead + " days before " + fmt(p.start) + ".");
            dateInput.reportValidity();
            return;
        }
        dateInput.setCustomValidity("");
        leadInput.value = days;
    }

    // Under the standard lead time (90 days): allowed, but the box is marked red.
    var leadBox = root.querySelector("[data-lead-box]");
    var standardLead = parseInt(root.getAttribute("data-standard-lead"), 10) || 90;
    function markShortLead() {
        if (!leadBox) return;
        var lead = parseInt(leadInput.value, 10);
        var short = !isNaN(lead) && lead < standardLead;
        leadBox.classList.toggle("is-short", short);
    }

    function refresh() {
        markShortLead();
        var p = period();
        var d = deadline();

        periodLabel.textContent = p ? periodText(p) : "—";
        deadlineOut.textContent = d ? fmt(d) : "—";
        if (document.activeElement !== dateInput) syncDateFromDays();

        refreshReminders(d);
    }

    var today = (function () { var n = new Date(); return utc(n.getFullYear(), n.getMonth(), n.getDate()); })();

    function weekday(date) { return date.toLocaleDateString("en-US", { timeZone: "UTC", weekday: "short" }); }

    function refreshReminders(d) {
        var rows = rowsBox.querySelectorAll("[data-reminder-row]:not(.is-leaving)");
        var seen = {};
        var valid = 0;

        rows.forEach(function (row) {
            var timing = timingOf(row);
            var input = row.querySelector("input[name=reminder_days]");
            var hint = row.querySelector("[data-reminder-date]");
            var off = offsetOf(row);

            row.setAttribute("data-timing", timing);
            row.querySelectorAll("[data-set-timing]").forEach(function (btn) {
                btn.setAttribute("aria-checked", btn.getAttribute("data-set-timing") === timing ? "true" : "false");
            });
            input.tabIndex = timing === "on" ? -1 : 0;

            var duplicate = off !== null && seen[off] === true;
            row.classList.toggle("is-duplicate", duplicate);
            if (off !== null) { seen[off] = true; if (!duplicate) valid += 1; }

            hint.textContent = "";
            if (off === null) return;
            if (!d) { hint.textContent = "Set the event period to see the date"; return; }

            var when = new Date(d.getTime() + off * DAY);
            var label = document.createElement("span");
            label.className = "when-label";
            label.textContent = "Sends";
            hint.appendChild(label);
            hint.appendChild(document.createTextNode(weekday(when) + ", " + shortDate(when)));
            if (duplicate) hint.appendChild(tag("Already added", true));
            else if (when < today) hint.appendChild(tag("Date has passed", true));
        });

        document.querySelectorAll("[data-preset]").forEach(function (chip) {
            chip.setAttribute("aria-pressed", seen[presetOffset(chip)] ? "true" : "false");
        });

        emptyNote.hidden = rows.length > 0;
        countNote.textContent = valid ? valid + (valid === 1 ? " reminder" : " reminders") : "No reminders";
        if (valid) { reminderError.hidden = true; remindersBox.classList.remove("is-invalid"); }
        countNote.classList.toggle("has-items", valid > 0);
        addButton.disabled = rows.length >= maxReminders;
    }

    function tag(text, warn) {
        var span = document.createElement("span");
        span.className = "when-tag" + (warn ? " warn" : "");
        span.textContent = text;
        return span;
    }

    function presetOffset(chip) {
        var timing = chip.getAttribute("data-timing");
        var days = parseInt(chip.getAttribute("data-days"), 10) || 0;
        return timing === "on" ? 0 : (timing === "before" ? -days : days);
    }

    function setTiming(row, timing) {
        var input = row.querySelector("input[name=reminder_days]");
        row.querySelector("[data-timing-input]").value = timing;
        if (timing === "on") input.value = "";
        else if (!input.value) input.value = "1";
    }

    // Keep rows in time order: earliest (most days before) first, then the deadline, then after.
    // Rows already in order are not touched, and never while the mouse is pressed: moving a row then loses the click.
    var pressed = false, released = null;
    function sortRows() {
        if (pressed) return;
        var rows = Array.prototype.slice.call(rowsBox.querySelectorAll("[data-reminder-row]"));
        var keyed = rows.map(function (row, index) {
            var off = offsetOf(row);
            return { row: row, key: off === null ? Infinity : off, index: index };
        });
        keyed.sort(function (a, b) { return a.key - b.key || a.index - b.index; });
        if (keyed.every(function (item, place) { return item.index === place; })) return;
        var focused = document.activeElement;
        keyed.forEach(function (item) { rowsBox.appendChild(item.row); });
        if (rowsBox.contains(focused)) focused.focus({ preventScroll: true });
    }

    function addRow(timing, days) {
        if (rowsBox.querySelectorAll("[data-reminder-row]:not(.is-leaving)").length >= maxReminders) return null;
        var node = template.content.firstElementChild.cloneNode(true);
        setTiming(node, timing || "before");
        if (timing !== "on") node.querySelector("input[name=reminder_days]").value = days === undefined || days === null ? "" : days;
        rowsBox.appendChild(node);
        refresh();
        return node;
    }

    function removeRow(row) {
        row.classList.add("is-leaving");
        window.setTimeout(function () { row.remove(); refresh(); }, 180);
        refresh();
    }

    addButton.addEventListener("click", function () {
        var row = addRow("before", "");
        if (row) row.querySelector("input[name=reminder_days]").focus();
    });

    document.querySelectorAll("[data-preset]").forEach(function (chip) {
        chip.addEventListener("click", function () {
            var off = presetOffset(chip);
            var matches = Array.prototype.filter.call(rowsBox.querySelectorAll("[data-reminder-row]:not(.is-leaving)"), function (row) {
                return offsetOf(row) === off;
            });
            if (matches.length) { matches.forEach(removeRow); return; }
            var timing = chip.getAttribute("data-timing");
            addRow(timing, timing === "on" ? "" : parseInt(chip.getAttribute("data-days"), 10));
            sortRows();
        });
    });

    rowsBox.addEventListener("click", function (event) {
        var row = event.target.closest("[data-reminder-row]");
        if (!row) return;

        if (event.target.closest("[data-remove-reminder]")) { removeRow(row); return; }

        var seg = event.target.closest("[data-set-timing]");
        if (seg) { setTiming(row, seg.getAttribute("data-set-timing")); refresh(); sortRows(); return; }

        var step = event.target.closest("[data-step]");
        if (step) {
            var input = row.querySelector("input[name=reminder_days]");
            var max = parseInt(input.max, 10) || 365;
            var next = (parseInt(input.value, 10) || 0) + parseInt(step.getAttribute("data-step"), 10);
            input.value = Math.min(max, Math.max(1, next));
            refresh();
            sortRows();
        }
    });

    rowsBox.addEventListener("pointerdown", function () { clearTimeout(released); pressed = true; });
    ["pointerup", "pointercancel"].forEach(function (name) {
        document.addEventListener(name, function () {
            if (!pressed) return;
            clearTimeout(released);
            released = setTimeout(function () { pressed = false; sortRows(); }, 300);  // after the click, also on a touch screen
        });
    });
    rowsBox.addEventListener("input", refresh);
    rowsBox.addEventListener("change", function () { refresh(); sortRows(); });
    [startInput, endInput, leadInput].forEach(function (el) {
        el.addEventListener("input", refresh);
        el.addEventListener("change", refresh);
    });
    dateInput.addEventListener("change", function () {
        syncDaysFromDate();
        dateInput.blur();
        refresh();
    });

    /* Advance notice: an event that starts in fewer than the required calendar days is saved only after a warning.
       app.js shows the warning (data-confirm); Proceed submits the form again, Cancel leaves it as it was. */
    var noticeDays = parseInt(root.getAttribute("data-notice-days"), 10) || 0;
    var noticeNow = parseInt(root.getAttribute("data-notice-now"), 10);
    var savedStart = root.getAttribute("data-saved-start") || "";
    var openedAt = Date.now();

    function daysUntilStart() {
        var today = Math.floor((noticeNow + Date.now() - openedAt) / DAY);  // right even if the page stays open past midnight
        return period().start.getTime() / DAY - today;
    }

    function setNoticeWarning() {
        if (!noticeDays || startInput.value === savedStart || daysUntilStart() >= noticeDays) return;
        form.setAttribute("data-confirm", "This event is scheduled less than " + noticeDays + " days before its implementation date. " +
            "The required advance planning period is " + noticeDays + " days. Are you sure you want to proceed with " +
            (savedStart ? "this change?" : "creating this event?"));
        form.setAttribute("data-confirm-title", "Warning");
        form.setAttribute("data-confirm-label", "Proceed");
        form.setAttribute("data-confirm-tone", "warning");
    }

    if (form) {
        form.addEventListener("submit", function (event) {
            form.removeAttribute("data-confirm");
            if (!period()) {
                event.preventDefault();
                periodError.textContent = "Select the start and end dates of the event period.";
                periodError.hidden = false;
                trigger.classList.add("is-invalid");
                trigger.focus();
                return;
            }
            // A before/after row needs its number of days; point at the first incomplete one.
            var bad = null;
            rowsBox.querySelectorAll("[data-reminder-row]").forEach(function (row) {
                var input = row.querySelector("input[name=reminder_days]");
                input.setCustomValidity("");
                if (timingOf(row) !== "on" && !input.value && !bad) {
                    input.setCustomValidity("Enter the number of days, or remove this reminder.");
                    bad = input;
                }
            });
            if (bad) { event.preventDefault(); bad.reportValidity(); return; }
            // At least one SMS reminder is required.
            if (!rowsBox.querySelector("[data-reminder-row]:not(.is-leaving)")) {
                event.preventDefault();
                reminderError.hidden = false;
                remindersBox.classList.add("is-invalid");
                remindersBox.scrollIntoView({ block: "center" });
                var first = remindersBox.querySelector("[data-preset]");
                if (first) first.focus({ preventScroll: true });
                return;
            }
            setNoticeWarning();
        });
    }

    refresh();
})();
