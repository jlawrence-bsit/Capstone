/* IT Asset Management, Import File: the button opens the device's file picker and the chosen file is sent at once to
   be read; its review opens next (nothing is saved before Confirm Import). */
(function () {
    "use strict";

    document.querySelectorAll("[data-asset-upload]").forEach(function (form) {
        var input = form.querySelector("[data-asset-file]");
        var button = form.querySelector("[data-asset-pick]");
        var label = form.querySelector("[data-asset-label]");

        button.addEventListener("click", function () {
            input.value = "";
            input.click();
        });

        input.addEventListener("change", function () {
            if (!input.files || !input.files[0]) return;
            button.disabled = true;
            label.textContent = "Reading file...";
            form.submit();
        });
    });

    // Back from the review with the browser's Back button: the button works again.
    window.addEventListener("pageshow", function () {
        document.querySelectorAll("[data-asset-upload]").forEach(function (form) {
            form.querySelector("[data-asset-pick]").disabled = false;
            form.querySelector("[data-asset-label]").textContent = "Import File";
        });
    });

    // Wide tables (the inventory, an imported file): one horizontal scroll position, shown by a scrollbar pinned to
    // the bottom of the screen, so the columns can be scrolled from any row. The table and the bar move each other;
    // the inventory results reload on their own, so they are connected again then.
    function connect(wrap) {
        var bar = wrap.nextElementSibling;
        if (!bar || !bar.hasAttribute("data-hscroll")) return;
        var track = bar.firstElementChild;
        var fit = function () {
            var overflowing = wrap.scrollWidth > wrap.clientWidth + 1;
            bar.hidden = !overflowing;
            wrap.classList.toggle("has-hscroll", overflowing);
            track.style.width = wrap.scrollWidth + "px";
            if (bar.scrollLeft !== wrap.scrollLeft) bar.scrollLeft = wrap.scrollLeft;
        };
        if (wrap.dataset.hscrollBound !== "1") {
            wrap.dataset.hscrollBound = "1";
            wrap.addEventListener("scroll", function () {
                if (bar.scrollLeft !== wrap.scrollLeft) bar.scrollLeft = wrap.scrollLeft;
            }, { passive: true });
            bar.addEventListener("scroll", function () {
                if (wrap.scrollLeft !== bar.scrollLeft) wrap.scrollLeft = bar.scrollLeft;
            }, { passive: true });
            if (window.ResizeObserver) {
                var watcher = new ResizeObserver(fit);
                watcher.observe(wrap);
                if (wrap.firstElementChild) watcher.observe(wrap.firstElementChild);
            }
        }
        fit();
    }
    function connectAll() { document.querySelectorAll("[data-hscroll-source]").forEach(connect); }
    connectAll();
    window.addEventListener("resize", connectAll);
    var results = document.getElementById("asset-results");
    if (results) new MutationObserver(connectAll).observe(results, { childList: true, subtree: true });
})();

/* Condition column (inventory, laboratory stations): a click on a condition opens a small editor beside it (a
   dropdown, Cancel and Save). Save sends the choice to the server, which keeps it and logs it; the cell then shows the
   saved condition. Only Cancel and Save close the editor. */
(function () {
    "use strict";

    if (!document.querySelector("[data-cond-edit]") && !document.getElementById("asset-results")) return;
    var editor = null;

    function close() {
        if (!editor) return;
        editor.box.remove();
        editor.cell.classList.remove("is-editing");
        editor = null;
        window.removeEventListener("scroll", place, true);
        window.removeEventListener("resize", place);
    }

    function place() {
        if (!editor) return;
        if (!document.body.contains(editor.cell)) { close(); return; }  // the results were reloaded
        var r = editor.cell.getBoundingClientRect(), box = editor.box, w = box.offsetWidth, h = box.offsetHeight;
        var v = visibleArea(editor.cell);
        // Scrolled sideways out of the table's view: the editor waits, out of sight, until its cell is back.
        box.style.visibility = v && (r.right < v.left + 20 || r.left > v.right - 20) ? "hidden" : "";
        var left = Math.min(Math.max(8, r.left), window.innerWidth - w - 8);
        var top = r.bottom + 6 + h > window.innerHeight - 8 ? Math.max(8, r.top - h - 6) : r.bottom + 6;
        box.style.left = left + "px";
        box.style.top = top + "px";
    }

    // The part of the table not covered by its pinned Actions column: {left, right} on screen, or null.
    function visibleArea(cell) {
        var wrap = cell.closest(".table-wrap");
        if (!wrap) return null;
        var v = wrap.getBoundingClientRect(), pinned = cell.parentElement.querySelector(".col-actions");
        var right = pinned && getComputedStyle(pinned).position === "sticky" ? pinned.getBoundingClientRect().left : v.right;
        return { left: v.left, right: right, wrap: wrap };
    }

    function open(cell) {
        close();
        var v = visibleArea(cell), r = cell.getBoundingClientRect();
        if (v && (r.left < v.left || r.right > v.right)) v.wrap.scrollLeft += r.left - v.left - (v.right - v.left - r.width) / 2;
        cell.scrollIntoView({ block: "nearest" });
        var table = cell.closest("table");
        var choices = JSON.parse(table.getAttribute("data-conditions") || "[]");
        var current = cell.querySelector("[data-cond-value]").textContent.trim();
        if (current && choices.indexOf(current) < 0) choices.push(current);

        var box = document.createElement("div");
        box.className = "cond-editor";
        box.setAttribute("role", "dialog");
        box.setAttribute("aria-label", "Change condition of " + cell.getAttribute("data-number"));
        box.innerHTML = '<label class="cond-editor-label" for="cond-editor-select">Condition</label>' +
            '<select id="cond-editor-select" data-menu></select>' +
            '<p class="cond-editor-error" role="alert" hidden></p>' +
            '<div class="cond-editor-actions"><button type="button" class="schedule-btn" data-cond-cancel>Cancel</button>' +
            '<button type="button" class="schedule-btn schedule-btn-primary" data-cond-save>Save</button></div>';
        var select = box.querySelector("select");
        [""].concat(choices).forEach(function (c) {
            var o = document.createElement("option");
            o.value = c; o.textContent = c || "Not set"; o.selected = c === current;
            select.appendChild(o);
        });
        document.body.appendChild(box);
        if (window.enhanceSelectMenus) window.enhanceSelectMenus(box);

        editor = { box: box, cell: cell, select: select, table: table };
        cell.classList.add("is-editing");
        place();
        window.addEventListener("scroll", place, true);
        window.addEventListener("resize", place);
        var first = box.querySelector(".smenu-trigger") || select;
        first.focus();

        box.querySelector("[data-cond-cancel]").addEventListener("click", function () { var c = editor.cell; close(); c.focus(); });
        box.querySelector("[data-cond-save]").addEventListener("click", save);
    }

    function showError(text) {
        var p = editor.box.querySelector(".cond-editor-error");
        p.textContent = text; p.hidden = false; place();
    }

    function save() {
        var ed = editor, button = ed.box.querySelector("[data-cond-save]"), cancel = ed.box.querySelector("[data-cond-cancel]");
        var body = new FormData();
        body.append("condition", ed.select.value);
        body.append("version", ed.cell.getAttribute("data-version") || "");
        button.disabled = cancel.disabled = true;
        button.textContent = "Saving...";
        ed.box.querySelector(".cond-editor-error").hidden = true;

        fetch(ed.cell.getAttribute("data-url"), {
            method: "POST", body: body, credentials: "same-origin",
            headers: { "X-CSRFToken": ed.table.getAttribute("data-csrf"), Accept: "application/json" }
        }).then(function (response) {
            return response.json().catch(function () { return { ok: false }; });
        }).then(function (data) {
            if (editor !== ed) return;
            button.disabled = cancel.disabled = false;
            button.textContent = "Save";
            if (data.version !== undefined) ed.cell.setAttribute("data-version", data.version);
            if (data.condition !== undefined) ed.cell.querySelector("[data-cond-value]").textContent = data.condition;
            if (!data.ok) {
                if (data.condition !== undefined) {
                    ed.select.value = data.condition;
                    ed.select.dispatchEvent(new Event("menu-sync"));
                }
                showError(data.message || "Unable to save the condition. Please try again.");
                return;
            }
            var cell = ed.cell;
            close();
            cell.focus();
            if (window.showToast) window.showToast(data.changed ? "success" : "info", data.message);
        }).catch(function () {
            if (editor !== ed) return;
            button.disabled = cancel.disabled = false;
            button.textContent = "Save";
            showError("Unable to reach the server. Check the connection and try again.");
        });
    }

    document.addEventListener("click", function (event) {
        var cell = event.target.closest("[data-cond-edit]");
        if (cell) open(cell);
    });
})();

/* Inventory, Description column (and the equipment of laboratory stations): pointing at the cell shows the whole text
   (data-tip, or the cell's own text) in a small tooltip beside it. The tooltip belongs to the page, not the table, so
   the table's scrolling area never cuts it off. */
(function () {
    "use strict";

    var results = document;
    var tip = null, cell = null, hideTimer = null;

    function make() {
        tip = document.createElement("div");
        tip.className = "desc-tip";
        tip.setAttribute("role", "tooltip");
        tip.id = "asset-desc-tip";
        document.body.appendChild(tip);
    }

    function place() {
        if (!cell || !tip) return;
        if (!document.body.contains(cell)) { hide(); return; }
        var r = cell.getBoundingClientRect(), w = tip.offsetWidth, h = tip.offsetHeight, gap = 8;
        var left = Math.min(Math.max(8, r.left), window.innerWidth - w - 8);
        var top = r.bottom + gap + h <= window.innerHeight - 8 ? r.bottom + gap : r.top - gap - h;
        tip.style.left = left + "px";
        tip.style.top = Math.max(8, top) + "px";
    }

    function show(target) {
        var text = (target.getAttribute("data-tip") || target.textContent || "").trim();
        if (!text) return;
        clearTimeout(hideTimer);
        if (!tip) make();
        cell = target;
        tip.textContent = text;
        cell.setAttribute("aria-describedby", tip.id);
        tip.hidden = false;
        place();
        requestAnimationFrame(function () { if (cell === target) tip.classList.add("is-shown"); });
        window.addEventListener("scroll", place, true);
        window.addEventListener("resize", place);
    }

    function hide() {
        if (!tip || !cell) return;
        cell.removeAttribute("aria-describedby");
        cell = null;
        tip.classList.remove("is-shown");
        window.removeEventListener("scroll", place, true);
        window.removeEventListener("resize", place);
        hideTimer = setTimeout(function () { if (!cell) tip.hidden = true; }, 160);
    }

    results.addEventListener("mouseover", function (event) {
        var target = event.target.closest("[data-desc-tip]");
        if (target && target !== cell) show(target);
    });
    results.addEventListener("mouseout", function (event) {
        var target = event.target.closest("[data-desc-tip]");
        if (target && target === cell && !target.contains(event.relatedTarget)) hide();
    });
})();

/* Laboratory, Waiting for a Station: Assign opens a small editor beside the button with the laboratory's stations and
   the slots (the slot read from the description, and the first station with that slot free, chosen already). Assign
   sends it; only Cancel and Assign close it. */
(function () {
    "use strict";

    var template = document.getElementById("assign-template");
    if (!template) return;
    var free = JSON.parse(template.getAttribute("data-free") || "{}");
    var editor = null;

    function close() {
        if (!editor) return;
        editor.box.remove();
        editor = null;
        window.removeEventListener("scroll", place, true);
        window.removeEventListener("resize", place);
    }

    function place() {
        if (!editor) return;
        var r = editor.button.getBoundingClientRect(), box = editor.box, w = box.offsetWidth, h = box.offsetHeight;
        box.style.left = Math.min(Math.max(8, r.right - w), window.innerWidth - w - 8) + "px";
        box.style.top = (r.bottom + 6 + h > window.innerHeight - 8 ? Math.max(8, r.top - h - 6) : r.bottom + 6) + "px";
    }

    function choose(select, value) {
        if (value === undefined || value === null) return;
        select.value = String(value);
        select.dispatchEvent(new Event("menu-sync"));
    }

    function open(button) {
        close();
        var box = template.content.firstElementChild.cloneNode(true);
        box.action = button.getAttribute("data-url");
        box.setAttribute("aria-label", "Assign property " + button.getAttribute("data-number") + " to a station");
        var station = box.querySelector("select[name=station]"), slot = box.querySelector("select[name=slot]");
        var wanted = button.getAttribute("data-slot");
        slot.value = wanted;
        if ((free[wanted] || []).length) station.value = String(free[wanted][0]);
        document.body.appendChild(box);
        if (window.enhanceSelectMenus) window.enhanceSelectMenus(box);
        // Another slot chosen: the first station with that slot free.
        slot.addEventListener("change", function () { choose(station, (free[slot.value] || [])[0]); });
        editor = { box: box, button: button };
        place();
        window.addEventListener("scroll", place, true);
        window.addEventListener("resize", place);
        (box.querySelector(".smenu-trigger") || station).focus();
        box.querySelector("[data-assign-cancel]").addEventListener("click", function () { var b = editor.button; close(); b.focus(); });
        box.addEventListener("submit", function () {
            var submit = box.querySelector("[type=submit]");
            submit.disabled = true;
            submit.textContent = submit.getAttribute("data-loading-text") || "Saving...";
        });
    }

    document.addEventListener("click", function (event) {
        var button = event.target.closest("[data-assign]");
        if (button && !button.disabled) open(button);
    });
})();

/* Station page (templates/lab_custodian/lab_station.html): the card under each slot shows the item chosen in its dropdown. */
(function () {
    "use strict";
    document.addEventListener("change", function (event) {
        var select = event.target;
        var slot = select.closest && select.closest("[data-slot]");
        if (!slot || select.tagName !== "SELECT") return;
        var card = slot.querySelector("[data-slot-card]");
        var option = select.options[select.selectedIndex];
        if (!card) return;
        if (!option || !option.value || !option.getAttribute("data-url")) { card.hidden = true; return; }
        var desc = option.getAttribute("data-desc") || "";
        var text = card.querySelector("[data-slot-desc]");
        text.textContent = desc;
        text.title = desc;
        card.querySelector("[data-slot-link]").href = option.getAttribute("data-url");
        var cond = option.getAttribute("data-cond") || "";
        var pill = card.querySelector("[data-slot-cond]");
        pill.textContent = cond;
        pill.setAttribute("data-condition", option.getAttribute("data-tone") || "");
        pill.hidden = !cond;
        var wrong = option.hasAttribute("data-wrong");
        card.querySelector("[data-slot-warn]").hidden = !wrong;
        card.classList.toggle("is-wrong", wrong);
        card.hidden = false;
    });
})();
