/* Imports are sent in the background, so a refused file never leaves the page: the reason is shown as a notification and
   the page stays as it is (search, filters, typed values). An accepted one opens its next page. The answers come from
   services/shared/import_reply.py; any other answer is an error page of the system, whose message is shown.
   window.sendImport(form, done): done() is called when the form can be used again. */
(function () {
    "use strict";

    function reason(response, text) {
        if (response.redirected) return "You have been signed out. Sign in again, then import the file.";
        var message = new DOMParser().parseFromString(text, "text/html").querySelector(".subtitle");
        return message && message.textContent.trim() || "Something went wrong and nothing was imported. Please try again.";
    }

    window.sendImport = function (form, done) {
        fetch(form.action, {
            method: "POST",
            body: new FormData(form),
            credentials: "same-origin",
            headers: { "X-Requested-With": "import", "Accept": "application/json" }
        }).then(function (response) {
            return response.text().then(function (text) {
                var answer = null;
                try { answer = JSON.parse(text); } catch (e) { /* an error page */ }
                if (!form.isConnected) return;  // another page was opened meanwhile
                if (response.ok && answer && answer.url) {
                    form.setAttribute("data-leaving", "");  // nothing is lost (unsaved_changes.js)
                    window.location.assign(answer.url);
                    return;
                }
                done();
                window.showToast("error", answer && answer.error || reason(response, text));
            });
        }).catch(function () {
            if (!form.isConnected) return;
            done();
            window.showToast("error", "The file could not be sent. Check the connection and that the file was not moved or changed, then try again.");
        });
    };

    // Confirm Import on a preview (form[data-import-confirm]). Cancel is sent the ordinary way.
    document.querySelectorAll("form[data-import-confirm]").forEach(function (form) {
        form.addEventListener("submit", function (event) {
            var button = event.submitter || form.querySelector("[data-loading-text]");
            if (!button || button.hasAttribute("formaction")) return;
            event.preventDefault();
            if (button.disabled) return;
            var buttons = form.querySelectorAll("button[type=submit]"), label = button.textContent;
            buttons.forEach(function (b) { b.disabled = true; });
            button.setAttribute("aria-busy", "true");
            button.textContent = button.getAttribute("data-loading-text") || label;
            window.sendImport(form, function () {
                buttons.forEach(function (b) { b.disabled = false; });
                button.removeAttribute("aria-busy");
                button.textContent = label;
            });
        });
    });
})();
