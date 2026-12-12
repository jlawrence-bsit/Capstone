(function () {
    "use strict";

    var HEX = /^#[0-9A-Fa-f]{6}$/;

    // Keep each colour picker and its hex field in sync.
    document.querySelectorAll(".color-pair").forEach(function (pair) {
        var picker = pair.querySelector("[data-color-picker]");
        var text = pair.querySelector("[data-color-text]");

        if (!picker || !text) return;

        picker.addEventListener("input", function () {
            text.value = picker.value.toUpperCase();
            text.setAttribute("aria-invalid", "false");
        });

        text.addEventListener("input", function () {
            var valid = HEX.test(text.value);

            text.setAttribute("aria-invalid", valid ? "false" : "true");

            if (valid) picker.value = text.value.toLowerCase();
        });
    });

    // Block submission with an invalid colour so the server is not the first to notice.
    document.querySelectorAll("form[data-position-form]").forEach(function (form) {
        form.addEventListener("submit", function (event) {
            var text = form.querySelector("[data-color-text]");

            if (text && !HEX.test(text.value)) {
                event.preventDefault();
                text.focus();
                text.setAttribute("aria-invalid", "true");
            }
        });
    });
})();
