/* Every mobile number field of the system ([data-phone-mask]): registration, sign-up changes, My Profile, Add Account
   and the SMS test. Load it before the script of the page. */
(function () {
    "use strict";

    /* Mobile numbers are always shown and sent as +63 9XX XXX XXXX; the +63 prefix cannot be removed. */
    function formatPhone(raw) {
        var text = String(raw || ""), prefixed = text.indexOf("+63") !== -1;
        // Without its +63, wherever the cursor was: a digit typed in front of it belongs to the number too.
        var digits = text.replace(/\+63/g, "").replace(/\D/g, "");
        if (!prefixed && digits.indexOf("63") === 0) digits = digits.slice(2);
        digits = digits.replace(/^0/, "");  // 0917... typed after the +63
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
            if ((event.key === "Backspace" && collapsed && start <= 4) || (event.key === "Delete" && collapsed && start < 4)) {
                event.preventDefault();
            }
        });
        input.addEventListener("focus", function () {
            window.setTimeout(function () {
                if ((input.selectionStart || 0) < 4) input.setSelectionRange(input.value.length, input.value.length);
            }, 0);
        });
    });
})();
