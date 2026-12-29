/* User Management: the reason dialog for suspending the ticked accounts, and the Copy button of a temporary password. */
(function () {
    "use strict";

    // Looked up on each event: a search replaces the list and its action bar without a page load.
    function suspendDialog() { return document.getElementById("suspend-dialog"); }

    if (suspendDialog()) {
        document.addEventListener("click", function (event) {
            var dialog = suspendDialog(), reason = dialog && dialog.querySelector("textarea");
            if (!dialog) return;
            if (event.target.closest("[data-suspend-open]")) {
                var count = document.querySelectorAll("input[data-bulk-item]:checked").length;
                dialog.querySelector("[data-suspend-text]").textContent =
                    (count === 1 ? "The selected account" : "The " + count + " selected accounts") + " will lose access until reactivated.";
                reason.value = "";
                dialog.showModal();
                reason.focus();
            } else if (event.target.closest("[data-suspend-cancel]")) {
                dialog.close();
            } else if (event.target.closest("[data-suspend-submit]")) {
                // This dialog is the confirmation, so the shared one is skipped.
                var short = reason.value.trim().length < 5;
                reason.setCustomValidity(short ? "Enter a reason of at least 5 characters." : "");
                if (short) { event.preventDefault(); reason.reportValidity(); return; }
                event.target.closest("[data-suspend-submit]").form.setAttribute("data-confirmed", "1");
            }
        });
        document.addEventListener("input", function (event) {
            if (event.target.closest("#suspend-dialog textarea")) event.target.setCustomValidity("");
        });
        // Keep the text out of "Reactivate", which sends the same form ("close" does not bubble).
        document.addEventListener("close", function (event) {
            if (event.target.id === "suspend-dialog") event.target.querySelector("textarea").value = "";
        }, true);
        window.addEventListener("pageshow", function () { if (suspendDialog() && suspendDialog().open) suspendDialog().close(); });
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
