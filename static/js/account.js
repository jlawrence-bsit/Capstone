(function () {
    "use strict";

    document.querySelectorAll("[data-code-input]").forEach(function (input) {
        input.addEventListener("input", function () { input.value = input.value.replace(/\D/g, ""); });
    });

    /* Countdown for the code's lifetime and the resend wait. */
    function clock(seconds) {
        var m = Math.floor(seconds / 60), s = seconds % 60;
        return m + ":" + (s < 10 ? "0" : "") + s;
    }

    document.querySelectorAll("[data-expires]").forEach(function (box) {
        var left = parseInt(box.getAttribute("data-expires"), 10) || 0;
        var text = box.querySelector("[data-expires-text]");
        function tick() {
            if (left <= 0) { box.textContent = "This code has expired. Resend a new one."; return; }
            text.textContent = clock(left);
            left -= 1;
            window.setTimeout(tick, 1000);
        }
        tick();
    });

    document.querySelectorAll("[data-cooldown]").forEach(function (button) {
        var left = parseInt(button.getAttribute("data-cooldown"), 10) || 0;
        var label = button.textContent;
        function tick() {
            if (left <= 0) { button.disabled = false; button.textContent = label; return; }
            button.disabled = true;
            button.textContent = label + " (" + left + ")";
            left -= 1;
            window.setTimeout(tick, 1000);
        }
        tick();
    });

    /* Password rules: each one is ticked as soon as it is met. The server checks them again. */
    var rules = document.querySelector("[data-password-rules]");
    if (rules) {
        var fresh = document.getElementById("pw-new"), again = document.getElementById("pw-confirm");
        var check = function () {
            var value = fresh.value;
            var met = {
                length: value.length >= (fresh.minLength > 0 ? fresh.minLength : 8), symbol: /[^A-Za-z0-9\s]/.test(value), letter: /[A-Za-z]/.test(value), number: /\d/.test(value),
                match: value !== "" && value === again.value
            };
            rules.querySelectorAll("[data-rule]").forEach(function (item) {
                item.classList.toggle("is-met", met[item.getAttribute("data-rule")]);
            });
        };
        fresh.addEventListener("input", check);
        again.addEventListener("input", check);
    }

    /* My Profile shows one view at a time: the overview, or the section named in the address
       (#personal, #email, #phone, #password, #activity). Links and Back change the hash, so the browser's Back button
       also returns to the overview; after a save or an error the server sends the user back to the same
       section. Without this script every section stays visible. */
    var page = document.querySelector("[data-profile-sections]");
    if (page) {
        var overview = page.querySelector("[data-section-overview]");
        var sections = Array.prototype.slice.call(page.querySelectorAll("[data-section]"));

        function find(id) {
            for (var i = 0; i < sections.length; i++) { if (sections[i].id === id) return sections[i]; }
            return null;
        }

        function show(id, moveFocus) {
            var current = find(id);
            overview.classList.toggle("is-current", !current);
            sections.forEach(function (section) { section.classList.toggle("is-current", section === current); });
            window.pageScrollTo(0);
            if (!moveFocus) return;
            var focusTarget = current ? current.querySelector("[data-section-title]") : overview.querySelector("[data-section-link]");
            if (focusTarget) focusTarget.focus({ preventScroll: true });
        }

        function fromHash() { return window.location.hash.replace(/^#/, ""); }

        page.classList.add("is-enhanced");
        var start = fromHash() || page.getAttribute("data-initial") || "";
        if (start && !fromHash() && find(start)) window.history.replaceState(null, "", "#" + start);
        show(start, false);

        window.addEventListener("hashchange", function () { show(fromHash(), true); });

        page.querySelectorAll("[data-section-back]").forEach(function (link) {
            link.addEventListener("click", function (event) {
                event.preventDefault();
                /* Back to the overview; the browser Back button then returns to this section. */
                window.history.pushState(null, "", window.location.pathname + window.location.search);
                show("", true);
            });
        });
        window.addEventListener("popstate", function () { show(fromHash(), true); });
    }
})();
