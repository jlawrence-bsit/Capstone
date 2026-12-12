(function () {
    "use strict";

    /* Mobile numbers are always shown and sent as +63 9XX XXX XXXX; the +63 prefix cannot be removed. */
    function formatPhone(raw) {
        var digits = String(raw || "").replace(/\D/g, "");
        if (digits.indexOf("63") === 0) digits = digits.slice(2);
        else if (digits.charAt(0) === "0") digits = digits.slice(1);
        digits = digits.slice(0, 10);
        var parts = [digits.slice(0, 3), digits.slice(3, 6), digits.slice(6, 10)].filter(Boolean);
        return "+63 " + parts.join(" ");
    }

    document.querySelectorAll("[data-phone-mask]").forEach(function (input) {
        input.value = formatPhone(input.value);
        input.addEventListener("input", function () { input.value = formatPhone(input.value); });
        input.addEventListener("keydown", function (event) {
            var start = input.selectionStart || 0;
            var collapsed = start === input.selectionEnd;
            if ((event.key === "Backspace" && collapsed && start <= 4) || (event.key === "Delete" && start < 4)) {
                event.preventDefault();
            }
        });
        input.addEventListener("focus", function () {
            window.setTimeout(function () {
                if ((input.selectionStart || 0) < 4) input.setSelectionRange(input.value.length, input.value.length);
            }, 0);
        });
    });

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

    /* Land on the right panel and open the change form after an error. */
    if (window.location.hash) {
        var target = document.querySelector(window.location.hash);
        if (target) target.scrollIntoView({ block: "start" });
    }
})();
