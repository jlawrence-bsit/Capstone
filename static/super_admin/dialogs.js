/* Dialogs of the Super Administrator's pages: a button with data-open-dialog="id" opens one, data-close-dialog closes
   it. data-fill-<name> on the button is put in the field of that name. Listens on the document: searches and filters
   replace the rows without a page load. */
(function () {
    "use strict";

    document.addEventListener("click", function (event) {
        var close = event.target.closest("[data-close-dialog]");
        if (close) { close.closest("dialog").close(); return; }

        var button = event.target.closest("[data-open-dialog]");
        var dialog = button && document.getElementById(button.getAttribute("data-open-dialog"));
        if (!dialog) return;
        dialog.querySelector("form").reset();
        Array.prototype.forEach.call(button.attributes, function (attribute) {
            var field = attribute.name.indexOf("data-fill-") === 0 &&
                dialog.querySelector("[name=" + attribute.name.slice(10) + "]");
            if (field) field.value = attribute.value;
        });
        dialog.showModal();
        var first = Array.prototype.find.call(dialog.querySelectorAll("input:not([type=hidden]), textarea, select"),
            function (field) { return !field.value; });
        if (first) first.focus();
    });
})();
