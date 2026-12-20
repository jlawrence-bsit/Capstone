/* User Management: the reason dialog for suspending the ticked accounts, and the Copy button of a temporary password. */
(function () {
    "use strict";

    var dialog = document.getElementById("suspend-dialog");
    var open = document.querySelector("[data-suspend-open]");

    if (dialog && open) {
        var reason = dialog.querySelector("textarea");
        open.addEventListener("click", function () {
            var count = document.querySelectorAll("input[data-bulk-item]:checked").length;
            dialog.querySelector("[data-suspend-text]").textContent =
                (count === 1 ? "The selected account" : "The " + count + " selected accounts") + " will lose access until reactivated.";
            dialog.showModal();
            reason.focus();
        });
        dialog.querySelector("[data-suspend-cancel]").addEventListener("click", function () { dialog.close(); });
        // This dialog is the confirmation, so the shared one is skipped.
        dialog.querySelector("[data-suspend-submit]").addEventListener("click", function (event) {
            var short = reason.value.trim().length < 5;
            reason.setCustomValidity(short ? "Enter a reason of at least 5 characters." : "");
            if (short) { event.preventDefault(); reason.reportValidity(); return; }
            this.form.setAttribute("data-confirmed", "1");
        });
        reason.addEventListener("input", function () { reason.setCustomValidity(""); });
        // Keep the text out of "Reactivate", which sends the same form.
        dialog.addEventListener("close", function () { reason.value = ""; });
        window.addEventListener("pageshow", function () { if (dialog.open) dialog.close(); });
    }

    document.querySelectorAll("[data-copy]").forEach(function (button) {
        var source = document.getElementById(button.getAttribute("data-copy"));
        button.addEventListener("click", function () {
            function done() {
                button.textContent = "Copied";
                window.setTimeout(function () { button.textContent = "Copy"; }, 2000);
            }
            function byHand() {  // no clipboard access (plain http): select the text so Ctrl+C works
                var range = document.createRange();
                range.selectNodeContents(source);
                var selection = window.getSelection();
                selection.removeAllRanges();
                selection.addRange(range);
                if (document.execCommand("copy")) done();
            }
            if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(source.textContent).then(done, byHand);
            else byHand();
        });
    });
})();
