/* Terms and Conditions update notice (layouts/app_shell.html, services/shared/terms_notice.py).

   Every signed-in page asks the server whether a newer version of the Terms and Conditions is waiting for this
   user: when the page opens, every POLL_MS after that and whenever the tab comes back into view. So the notice
   reaches users who are already signed in, without signing out and in again. "View Updated Terms" shows the new
   version inside the pop-up; "Acknowledge" records that the user was told and closes it. The pop-up cannot be
   closed with Esc: it stays until it is acknowledged (in this tab or another one). */
(function () {
  "use strict";

  var POLL_MS = 30 * 1000;
  var dialog = document.getElementById("terms-notice");
  if (!dialog || typeof dialog.showModal !== "function") { return; }

  var viewBtn = dialog.querySelector("[data-terms-view]");
  var ackBtn = dialog.querySelector("[data-terms-ack]");
  var doc = dialog.querySelector("[data-terms-document]");
  var error = dialog.querySelector("[data-terms-error]");
  var current = null, timer = null, busy = false;

  function schedule(ms) { clearTimeout(timer); timer = setTimeout(check, ms); }

  function otherDialogOpen() {
    var open = document.querySelectorAll("dialog[open]");
    for (var i = 0; i < open.length; i++) { if (open[i] !== dialog) { return true; } }
    return false;
  }

  function reading(on) {
    doc.hidden = !on;
    dialog.classList.toggle("is-reading", on);
    viewBtn.textContent = on ? "Hide Terms" : "View Updated Terms";
    viewBtn.setAttribute("aria-expanded", on ? "true" : "false");
    if (on) { doc.scrollTop = 0; doc.focus(); }
  }

  function show(version) {
    var same = current && current.id === version.id;
    current = version;
    dialog.querySelector("[data-terms-version]").textContent = "Version " + version.number;
    dialog.querySelector("[data-terms-published]").textContent = version.published || "\u2014";
    if (!same) { doc.textContent = version.content; reading(false); error.hidden = true; }
    if (dialog.open) { return; }
    // Another pop-up or confirmation is on screen: wait for it to close, then show this one.
    if (otherDialogOpen()) { schedule(3000); return false; }
    dialog.showModal();
    dialog.focus();
  }

  function hide() {
    current = null;
    if (dialog.open) { dialog.close(); }
  }

  function check() {
    if (document.hidden) { schedule(POLL_MS); return; }
    fetch(dialog.getAttribute("data-url"), {
      credentials: "same-origin",
      headers: { Accept: "application/json", "X-Requested-With": "fetch" }
    })
      .then(function (r) { return r.ok ? r.json() : Promise.reject(r.status); })
      .then(function (data) {
        if (data && data.version) {
          if (show(data.version) === false) { return; }  // already rescheduled
        } else if (!busy) {
          hide();  // acknowledged elsewhere
        }
        schedule(POLL_MS);
      })
      .catch(function () { schedule(POLL_MS * 2); });
  }

  viewBtn.addEventListener("click", function () { reading(doc.hidden); });

  ackBtn.addEventListener("click", function () {
    if (!current || busy) { return; }
    busy = true;
    ackBtn.disabled = true;
    error.hidden = true;
    fetch(dialog.getAttribute("data-ack-url").replace("/0/", "/" + current.id + "/"), {
      method: "POST",
      credentials: "same-origin",
      headers: { "X-CSRFToken": dialog.getAttribute("data-csrf"), Accept: "application/json" }
    })
      .then(function (r) { if (!r.ok) { throw new Error(String(r.status)); } })
      .then(function () { hide(); schedule(POLL_MS); })
      .catch(function () { error.hidden = false; })
      .then(function () { busy = false; ackBtn.disabled = false; });
  });

  // It is acknowledged, not dismissed.
  dialog.addEventListener("cancel", function (event) { event.preventDefault(); });

  document.addEventListener("visibilitychange", function () { if (!document.hidden) { schedule(0); } });
  schedule(0);
})();
