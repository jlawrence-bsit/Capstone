/* The Offices button of Proposal Management: a pop-up with the offices proposals go through. Everything in it is saved at
   once and shown in it, without loading the page again; the page behind is refreshed when the pop-up closes. Add Office and
   the pencil of each row open the same small dialog. */
(function () {
    "use strict";

    var changed = false;

    function box() { return document.getElementById("offices-dialog"); }
    function editor() { return document.getElementById("office-dialog"); }
    function say(line, text, kind) {
        line.textContent = text || "";
        line.hidden = !text;
        line.classList.toggle("is-error", kind === "error");
    }

    function openList() {
        say(box().querySelector("[data-office-message]"), "");
        box().showModal();
    }

    function openEditor(title, url, value, choice) {
        var dialog = editor(), form = dialog.querySelector("form"), name = form.elements.office_name, starting = form.elements.is_default;
        dialog.querySelector("h3").textContent = title;
        form.action = url;
        name.value = value;
        starting.checked = choice.checked;
        starting.disabled = choice.disabled;
        dialog.querySelector("[data-office-default]").hidden = choice.hidden;
        say(dialog.querySelector("[data-office-error]"), "");
        dialog.showModal();
        name.focus();
        name.select();
    }

    document.addEventListener("office:moved", function () { changed = true; });

    document.addEventListener("click", function (event) {
        var edit = event.target.closest("[data-office-edit]");
        if (event.target.closest("[data-offices-open]")) {
            openList();
        } else if (event.target.closest("[data-offices-close]")) {
            box().close();
            if (changed) window.officesSaved().then(function () { window.location.reload(); });
        } else if (edit) {
            var current = edit.hasAttribute("data-default");
            openEditor("Edit Office", edit.dataset.url, edit.dataset.name,
                { checked: current, disabled: current, hidden: !edit.hasAttribute("data-active") });
        } else if (event.target.closest("[data-office-add]")) {
            openEditor("Add Office", editor().querySelector("form").dataset.addUrl, "", { checked: false, disabled: true, hidden: true });
        } else if (event.target.closest("[data-office-close]")) {
            editor().close();
        }
    });

    /* Before the page's own handling of forms (js/app.js), which would load the page; it still asks its question first. */
    document.addEventListener("submit", function (event) {
        var form = event.target;
        if (!form.matches("[data-office-form]")) return;
        if (form.hasAttribute("data-confirm") && form.getAttribute("data-confirmed") !== "1") return;
        event.preventDefault();
        event.stopPropagation();
        form.removeAttribute("data-confirmed");

        var button = form.querySelector("[type=submit]");
        if (button.disabled) return;
        var editing = editor().contains(form);
        var body = new FormData(form);
        button.disabled = true;
        window.officesSaved().then(function () {  // an order still being saved goes first
            return fetch(form.action, { method: "POST", body: body, credentials: "same-origin", headers: { Accept: "application/json" } });
        }).then(function (response) {
            if (!response.ok || (response.headers.get("Content-Type") || "").indexOf("application/json") === -1) throw new Error("not saved");
            return response.json();
        }).then(function (answer) {
            if (editing && answer.kind === "error") {
                say(editor().querySelector("[data-office-error]"), answer.message, "error");
                form.elements.office_name.focus();
                return;
            }
            if (answer.kind === "success") changed = true;
            box().querySelector("[data-office-list]").innerHTML = answer.html;
            say(box().querySelector("[data-office-message]"), answer.message, answer.kind);
            if (editing) editor().close();
        }).catch(function () {
            say(editing ? editor().querySelector("[data-office-error]") : box().querySelector("[data-office-message]"),
                "Unable to save. Please reload the page and try again.", "error");
        }).then(function () { button.disabled = false; });
    }, true);

    if (window.location.hash === "#offices" && box()) {  // the old address of the offices page
        window.history.replaceState(window.history.state, "", window.location.pathname + window.location.search);
        openList();
    }
})();

/* Order of the offices. Drag a handle with the mouse or a finger, or focus it and press the up and down arrow keys.
   The new place is saved once, when the row is dropped or the keys rest. The starting office stays first: trying to move
   it only shakes its row. The order is the routing order of proposals: the last office is the final one. */
(function () {
    "use strict";

    var queue = Promise.resolve();
    var drag = null;
    var timer = null;
    var waiting = null;  // saves the place reached with the keys

    window.officesSaved = function () { saveNow(); return queue; };

    function tell(text) { document.querySelector("[data-office-status]").textContent = text; }
    function listOf(row) { return row.closest("[data-office-list]"); }
    function rowsOf(body) { return Array.prototype.slice.call(body.querySelectorAll("[data-office]")); }
    function placeOf(row) { return rowsOf(row.parentNode).indexOf(row) + 1; }

    function number(body) {
        rowsOf(body).forEach(function (row, index) { row.querySelector("[data-office-place]").textContent = index + 1; });
    }

    function isLocked(row) { return !!row.querySelector("[data-office-locked]"); }

    function refuse(row) {
        tell(row.querySelector("[data-office-locked]").getAttribute("data-office-locked"));
        if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
        row.getAnimations().forEach(function (animation) { animation.cancel(); });
        // The row passes the edge of the list for a moment, which must not bring up a scroll bar under it.
        var list = listOf(row);
        if (list.scrollWidth <= list.clientWidth) list.style.overflowX = "hidden";
        var shake = row.animate([0, -7, 7, -5, 5, -3, 0].map(function (x) { return { transform: "translateX(" + x + "px)" }; }),
            { duration: 380, easing: "ease-in-out" });
        shake.onfinish = function () { list.style.overflowX = ""; };
    }

    /* The neighbours move around the row, never the row itself, so its handle keeps the focus and the pointer. */
    function step(row, down) {
        var other = down ? row.nextElementSibling : row.previousElementSibling;
        if (!other || isLocked(other)) return false;
        row.parentNode.insertBefore(other, down ? row : row.nextElementSibling);
        number(row.parentNode);
        return true;
    }

    function save(grip) {
        var row = grip.closest("[data-office]");
        var place = placeOf(row);
        var body = new FormData();
        body.append("place", place);
        body.append("csrf_token", row.closest("table").dataset.csrf);
        queue = queue.then(function () {
            return fetch(grip.dataset.url, { method: "POST", body: body, credentials: "same-origin" });
        }).then(function (response) {
            if (response.status !== 204) throw new Error("not saved");
            tell(row.querySelector(".office-name").textContent + " is now number " + place + ".");
            document.dispatchEvent(new Event("office:moved"));
        }).catch(function () {
            var line = document.querySelector("[data-office-message]");
            line.textContent = "Unable to save the order. Please reload the page and try again.";
            line.hidden = false;
            line.classList.add("is-error");
        });
    }

    /* While dragging, rows are only shifted on screen, at most once per frame. The table itself changes once, on drop. */
    function frame() {
        if (!drag) return;
        drag.waiting = false;

        var edge = drag.y < drag.view.top + 30 ? -8 : drag.y > drag.view.bottom - 30 ? 8 : 0;
        if (edge) {
            var before = drag.list.scrollTop;
            drag.list.scrollTop += edge;
            if (drag.list.scrollTop !== before) request();  // keeps scrolling while the pointer rests at the edge
        }

        var rows = drag.rows;
        var own = drag.boxes[drag.from];
        var first = drag.boxes[drag.top];
        var last = drag.boxes[drag.bottom];
        var shift = drag.y + drag.list.scrollTop - drag.start;
        shift = Math.max(first.top - own.top, Math.min(last.bottom - own.bottom, shift));
        drag.row.style.transform = "translateY(" + shift + "px)";

        var to = drag.from;
        drag.boxes.forEach(function (box, index) {
            var middle = (box.top + box.bottom) / 2;
            if (index >= drag.top && index < drag.from && own.top + shift < middle) to = Math.min(to, index);
            if (index > drag.from && index <= drag.bottom && own.bottom + shift > middle) to = Math.max(to, index);
        });
        if (to === drag.to) return;

        drag.to = to;
        rows.forEach(function (row, index) {
            var place = index;
            if (index === drag.from) place = to;
            else if (index > drag.from && index <= to) place = index - 1;
            else if (index < drag.from && index >= to) place = index + 1;
            if (index !== drag.from) row.style.transform = place === index ? "" : "translateY(" + (place - index) * drag.size + "px)";
            row.querySelector("[data-office-place]").textContent = place + 1;
        });
    }

    function request() {
        if (drag.waiting) return;
        drag.waiting = true;
        requestAnimationFrame(frame);
    }

    document.addEventListener("pointerdown", function (event) {
        var grip = event.target.closest("[data-office-grip]");
        if (!grip || drag || event.button !== 0) return;
        saveNow();
        var row = grip.closest("[data-office]");
        if (isLocked(row)) return refuse(row);
        var rows = rowsOf(row.parentNode);
        row.classList.add("is-dragging");
        document.documentElement.classList.add("is-reordering");  // on a phone this also makes the cards short

        var list = listOf(row);
        var boxes = rows.map(function (item) {
            var box = item.getBoundingClientRect();
            return { top: box.top + list.scrollTop, bottom: box.bottom + list.scrollTop };
        });
        var from = rows.indexOf(row);
        drag = {
            id: event.pointerId, grip: grip, row: row, rows: rows, boxes: boxes, from: from, to: from, waiting: false, list: list, view: list.getBoundingClientRect(),
            top: isLocked(rows[0]) ? 1 : 0,  // the highest place it can go to
            bottom: isLocked(rows[rows.length - 1]) ? rows.length - 2 : rows.length - 1,  // and the lowest
            y: event.clientY, start: event.clientY + list.scrollTop,
            size: boxes[from].bottom - boxes[from].top + (rows.length > 1 ? boxes[1].top - boxes[0].bottom : 0)
        };
    });

    document.addEventListener("pointermove", function (event) {
        if (!drag || event.pointerId !== drag.id) return;
        drag.y = event.clientY;
        request();
    });

    function drop(event) {
        if (!drag || event.pointerId !== drag.id) return;
        if (event.type === "pointerup") {
            drag.y = event.clientY;
            frame();
        }
        var done = drag;
        drag = null;
        var body = done.row.parentNode;
        var to = event.type === "pointerup" ? done.to : done.from;
        var before = done.row.getBoundingClientRect().top;

        document.documentElement.classList.remove("is-reordering");
        done.rows.forEach(function (row) { row.style.transform = ""; });
        if (to !== done.from) {
            body.insertBefore(done.row, to > done.from ? done.rows[to].nextSibling : done.rows[to]);
            done.grip.focus({ preventScroll: true, focusVisible: false });
        }
        number(body);

        // The row glides from the pointer into its place.
        var after = done.row.getBoundingClientRect().top;
        var calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        var glide = done.row.animate([{ transform: "translateY(" + (before - after) + "px)" }, { transform: "none" }],
            { duration: calm ? 0 : 140, easing: "ease-out" });
        glide.onfinish = function () {
            done.row.classList.remove("is-dragging");
            done.row.scrollIntoView({ block: "nearest" });
        };
        if (to !== done.from) save(done.grip);
    }
    document.addEventListener("pointerup", drop);
    document.addEventListener("pointercancel", drop);

    function saveNow() {
        clearTimeout(timer);
        if (waiting) waiting();
        waiting = null;
    }

    document.addEventListener("keydown", function (event) {
        var grip = event.target.closest && event.target.closest("[data-office-grip]");
        if (!grip || (event.key !== "ArrowUp" && event.key !== "ArrowDown")) return;
        event.preventDefault();
        var row = grip.closest("[data-office]");
        if (isLocked(row)) return refuse(row);
        if (!step(row, event.key === "ArrowDown")) return;
        waiting = function () { save(grip); };
        clearTimeout(timer);
        timer = setTimeout(saveNow, 600);
    });
    document.addEventListener("focusout", function (event) {
        if (event.target.closest("[data-office-grip]")) saveNow();
    });
})();
