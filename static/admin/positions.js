/* Registration positions: the picker, the color code and the suggested colors of a position follow each other, and its
   card shows the color before it is saved. */
(function () {
    "use strict";

    var HEX = /^#[0-9A-Fa-f]{6}$/;

    document.querySelectorAll("[data-position-row]").forEach(function (row) {
        var picker = row.querySelector("[data-color-picker]");
        var text = row.querySelector("[data-color-text]");
        var badge = row.querySelector(".position-badge");
        var swatches = row.querySelectorAll("[data-swatch]");

        function show() {
            var valid = HEX.test(text.value);
            text.setAttribute("aria-invalid", valid ? "false" : "true");
            swatches.forEach(function (swatch) {
                swatch.setAttribute("aria-pressed", swatch.value === text.value.toUpperCase() ? "true" : "false");
            });
            if (!valid) return;
            picker.value = text.value.toLowerCase();
            row.style.setProperty("--position-color", text.value);
            if (badge) badge.style.setProperty("--position-color", text.value);
        }

        function choose(color) {
            text.value = color.toUpperCase();
            text.dispatchEvent(new Event("input", { bubbles: true }));
        }

        picker.addEventListener("input", function () { choose(picker.value); });
        swatches.forEach(function (swatch) {
            swatch.addEventListener("click", function () { choose(swatch.value); });
        });
        text.addEventListener("input", show);
        show();
    });
})();
