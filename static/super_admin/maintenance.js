(function () {
    "use strict";

    var script = document.currentScript;
    var PHRASE = script ? script.getAttribute("data-phrase") : "RESTORE";

    var dialog = document.getElementById("restore-dialog");
    var form = document.getElementById("restore-form");
    var nameEl = document.getElementById("restore-name");
    var confirmation = document.getElementById("restore-confirmation");
    var password = document.getElementById("restore-password");
    var submit = document.getElementById("restore-submit");
    var cancel = document.getElementById("restore-cancel");

    if (!dialog || !form || typeof dialog.showModal !== "function") return;

    function updateState() {
        submit.disabled = confirmation.value.trim() !== PHRASE || password.value === "";
    }

    document.querySelectorAll("[data-restore]").forEach(function (button) {
        button.addEventListener("click", function () {
            form.setAttribute("action", button.getAttribute("data-restore-url"));
            nameEl.textContent = button.getAttribute("data-restore");
            confirmation.value = "";
            password.value = "";
            updateState();
            dialog.showModal();
            confirmation.focus();
        });
    });

    confirmation.addEventListener("input", updateState);
    password.addEventListener("input", updateState);

    cancel.addEventListener("click", function () {
        dialog.close();
    });

    dialog.addEventListener("click", function (event) {
        if (event.target === dialog) dialog.close();
    });
})();
