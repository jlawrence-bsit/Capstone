/* A button with data-dialog-open="<id>" opens that dialog; [data-dialog-close] or a click outside closes it. */
(function () {
    "use strict";

    document.querySelectorAll("[data-dialog-open]").forEach(function (button) {
        var dialog = document.getElementById(button.getAttribute("data-dialog-open"));
        if (!dialog) return;
        button.addEventListener("click", function () {
            dialog.showModal();
            var field = dialog.querySelector("textarea, input:not([type=hidden])");
            if (field) field.focus();
        });
        dialog.addEventListener("click", function (event) {
            if (event.target.closest("[data-dialog-close]")) dialog.close();
        });
    });
})();
