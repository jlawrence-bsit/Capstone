/* IT Asset Management, Import: the button opens the device's file picker and the chosen file is sent at once to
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
            var file = input.files && input.files[0];
            if (!file) return;
            var maxMb = parseInt(input.getAttribute("data-max-mb"), 10) || 50;  // asset_imports.MAX_FILE_BYTES
            if (file.size > maxMb * 1024 * 1024) {  // said at once, before a long upload
                input.value = "";
                window.showToast("error", "“" + file.name + "” is larger than " + maxMb + " MB. Split it into smaller files.");
                return;
            }
            button.disabled = true;
            label.textContent = "Reading file...";
            window.sendImport(form, function () {
                input.value = "";
                button.disabled = false;
                label.textContent = "Import";
            });
        });
    });

    // Back from the review with the browser's Back button: the button works again.
    window.addEventListener("pageshow", function () {
        document.querySelectorAll("[data-asset-upload]").forEach(function (form) {
            form.querySelector("[data-asset-pick]").disabled = false;
            form.querySelector("[data-asset-label]").textContent = "Import";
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
        pill.hidden = !cond;
        var wrong = option.hasAttribute("data-wrong");
        card.querySelector("[data-slot-warn]").hidden = !wrong;
        card.classList.toggle("is-wrong", wrong);
        card.hidden = false;
    });
})();
