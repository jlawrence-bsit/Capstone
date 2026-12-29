/* System Health: "Send Test" of the Email and SMS services. The answer is shown in the dialog; closing it afterwards
   opens the page again, so the card, the banner and the counts show the test. */
(function () {
    "use strict";

    document.querySelectorAll("dialog.service-test").forEach(function (dialog) {
        var form = dialog.querySelector("form"), input = form.querySelector("[name=to]");
        var result = form.querySelector(".service-test-result"), send = form.querySelector("[type=submit]");
        var close = form.querySelector("[data-test-close]"), opener = document.querySelector("[data-service-test=" + dialog.id.slice(5) + "]");
        var sending = false, tested = false;

        function say(text, state) {
            result.hidden = !text;
            result.textContent = text;
            result.className = "service-test-result" + (state ? " is-" + state : "");
        }

        opener.addEventListener("click", function () {
            say("");
            dialog.showModal();
            input.focus();
            // A mobile number keeps its +63: only what follows it is selected.
            if (input.hasAttribute("data-phone-mask")) input.setSelectionRange(4, input.value.length);
            else if (input.value) input.select();
        });
        close.addEventListener("click", function () { dialog.close(); });
        dialog.addEventListener("cancel", function (event) { if (sending) event.preventDefault(); });
        dialog.addEventListener("close", function () { if (tested) window.location.reload(); });

        form.addEventListener("submit", async function (event) {
            event.preventDefault();
            event.stopPropagation();
            if (sending) return;
            sending = true;
            send.disabled = close.disabled = true;
            send.textContent = "Sending...";
            say("");
            try {
                var response = await fetch(form.action, { method: "POST", body: new FormData(form), credentials: "same-origin" });
                var json = (response.headers.get("Content-Type") || "").indexOf("json") !== -1;
                if (json) {
                    var answer = await response.json();
                    if (!answer.field) tested = true;
                    say(answer.message, answer.ok ? "ok" : "bad");
                    if (answer.field) input.focus();
                } else {
                    say(response.status === 429 ? "Too many tests in the last hour. Try again later."
                        : "The test could not be sent. Refresh the page and try again.", "bad");
                }
            } catch (error) {
                say("The server did not answer. Check the connection and try again.", "bad");
            }
            sending = false;
            send.disabled = close.disabled = false;
            send.textContent = tested ? "Send Again" : "Send Test";
            close.textContent = tested ? "Done" : "Cancel";
        });
    });
})();
