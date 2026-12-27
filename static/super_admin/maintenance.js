(function () {
    "use strict";

    var script = document.currentScript;
    var PHRASE = script ? script.getAttribute("data-phrase") : "RESTORE";

    var dialog, form, nameEl, confirmation, password, submit;
    function find() {
        dialog = document.getElementById("restore-dialog");
        form = document.getElementById("restore-form");
        nameEl = document.getElementById("restore-name");
        confirmation = document.getElementById("restore-confirmation");
        password = document.getElementById("restore-password");
        submit = document.getElementById("restore-submit");
    }
    find();

    if (!dialog || !form || typeof dialog.showModal !== "function") return;

    function updateState() {
        submit.disabled = confirmation.value.trim() !== PHRASE || password.value === "";
    }

    // Looked up on each event: the filters replace the list, and fields in the page, without a page load.
    document.addEventListener("click", function (event) {
        var button = event.target.closest("[data-restore]");
        if (button) {
            find();
            form.setAttribute("action", button.getAttribute("data-restore-url"));
            nameEl.textContent = button.getAttribute("data-restore");
            confirmation.value = "";
            password.value = "";
            updateState();
            dialog.showModal();
            confirmation.focus();
        } else if (event.target.closest("#restore-cancel")) {
            dialog.close();
        }
    });
    document.addEventListener("input", function (event) {
        if (event.target === confirmation || event.target === password) updateState();
    });
})();
