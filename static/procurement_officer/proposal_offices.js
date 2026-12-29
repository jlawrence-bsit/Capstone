/* Proposal offices, typed in the table itself. A name is saved with Enter or on leaving it, and Escape puts it back; the
   last row adds an office, and is ready for the next one after each. A name that is refused stays there to be corrected. */
(function () {
    "use strict";

    var KEY = "newOffice";
    var added = document.querySelector("[data-office-new]");
    if (!added) return;
    var box = added.elements.office_name;

    function keep(value) { try { sessionStorage.setItem(KEY, value); } catch (e) { /* storage off: nothing to put back */ } }

    try {
        var typed = sessionStorage.getItem(KEY);
        sessionStorage.removeItem(KEY);
        if (typed !== null) {
            if (document.querySelector(".flash-error")) box.value = typed;
            box.focus();
        }
    } catch (e) { /* storage off */ }

    document.addEventListener("submit", function (event) {
        if (event.target === added) keep(box.value);
    });

    document.addEventListener("change", function (event) {
        var form = event.target.closest("[data-office-rename]");
        if (!form) return;
        var name = event.target;
        if (!name.value.trim() || name.value.trim() === name.defaultValue) name.value = name.defaultValue;  // nothing new
        else form.requestSubmit();
    });

    document.addEventListener("keydown", function (event) {
        var form = event.target.closest && event.target.closest("[data-office-rename]");
        if (!form) return;
        if (event.key === "Escape") event.target.value = event.target.defaultValue;
        if (event.key !== "Escape" && event.key !== "Enter") return;
        event.preventDefault();
        event.target.blur();  // saves it, when it changed
    });
})();

/* Order of the offices. Drag a handle with the mouse or a finger, or focus it and press the up and down arrow keys.
   The new place is saved once, when the row is dropped or the keys rest. The starting office stays first: trying to move
   it only shakes its row. The order is the routing order of proposals: the last office is the final one. */
(function () {
    "use strict";

    var status = document.querySelector("[data-office-status]");
    var queue = Promise.resolve();
    var drag = null;
    var timer = null;
    var waiting = null;  // saves the place reached with the keys

    function rowsOf(body) { return Array.prototype.slice.call(body.querySelectorAll("[data-office]")); }
    function placeOf(row) { return rowsOf(row.parentNode).indexOf(row) + 1; }

    function number(body) {
        rowsOf(body).forEach(function (row, index) { row.querySelector("[data-office-place]").textContent = index + 1; });
    }

    function isLocked(row) { return !!row.querySelector("[data-office-locked]"); }

    function refuse(row) {
        if (status) status.textContent = row.querySelector("[data-office-locked]").getAttribute("data-office-locked");
        if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
        row.getAnimations().forEach(function (animation) { animation.cancel(); });
        // The row passes the edge of the list for a moment, which must not bring up a scroll bar under it.
        var list = row.closest(".table-wrap");
        if (list.scrollWidth <= list.clientWidth) list.style.overflowX = "hidden";
        var shake = row.animate([0, -7, 7, -5, 5, -3, 0].map(function (x) { return { transform: "translateX(" + x + "px)" }; }),
            { duration: 380, easing: "ease-in-out" });
        shake.onfinish = function () { list.style.overflowX = ""; };
    }

    /* The neighbours move around the row, never the row itself, so its handle keeps the focus and the pointer. */
    function step(row, down) {
        var other = down ? row.nextElementSibling : row.previousElementSibling;
        if (!other || !other.hasAttribute("data-office") || isLocked(other)) return false;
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
            if (status) status.textContent = row.querySelector(".office-name").value + " is now number " + place + ".";
        }).catch(function () {
            window.showToast("error", "Unable to save the order. Please reload the page and try again.");
        });
    }

    /* While dragging, rows are only shifted on screen, at most once per frame. The table itself changes once, on drop. */
    function frame() {
        if (!drag) return;
        drag.waiting = false;

        var edge = drag.y < 70 ? -10 : drag.y > window.innerHeight - 50 ? 10 : 0;
        if (edge) {
            var before = window.pageScrollY();
            window.pageScrollBy(edge);
            if (window.pageScrollY() !== before) request();  // keeps scrolling while the pointer rests at the edge
        }

        var rows = drag.rows;
        var own = drag.boxes[drag.from];
        var first = drag.boxes[drag.top];
        var last = drag.boxes[drag.bottom];
        var shift = drag.y + window.pageScrollY() - drag.start;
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

        var boxes = rows.map(function (item) {
            var box = item.getBoundingClientRect();
            return { top: box.top + window.pageScrollY(), bottom: box.bottom + window.pageScrollY() };
        });
        var from = rows.indexOf(row);
        drag = {
            id: event.pointerId, grip: grip, row: row, rows: rows, boxes: boxes, from: from, to: from, waiting: false,
            top: isLocked(rows[0]) ? 1 : 0,  // the highest place it can go to
            bottom: isLocked(rows[rows.length - 1]) ? rows.length - 2 : rows.length - 1,  // and the lowest
            y: event.clientY, start: event.clientY + window.pageScrollY(),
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
