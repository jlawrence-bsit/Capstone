/* The password of a password-protected PDF that the system must read (Import from Proposal, the Proposal No. of event
   documents). window.askPdfPassword(fileName, wrong) opens the dialog and resolves with the password typed, or with
   null when the dialog is cancelled. `wrong` says that the password given before was incorrect. The password is only
   sent with the file to be read; it is never kept. */
(function () {
  "use strict";
  var dialog, field, error, name, show, pending = null;

  function build() {
    dialog = document.createElement("dialog");
    dialog.className = "reminder-dialog pdf-password-dialog";
    dialog.setAttribute("data-urgency", "none");
    dialog.setAttribute("aria-labelledby", "pdfpw-title");
    dialog.setAttribute("aria-describedby", "pdfpw-message");
    dialog.innerHTML =
      '<form method="dialog" novalidate>' +
      '  <header class="rpop-head">' +
      '    <span class="rpop-badge" aria-hidden="true"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg></span>' +
      '    <div class="rpop-heading">' +
      '      <span class="rpop-eyebrow">Protected document</span>' +
      '      <h3 id="pdfpw-title">Password-Protected Document Detected</h3>' +
      '    </div>' +
      '  </header>' +
      '  <p class="rpop-body" id="pdfpw-message">The uploaded document is password-protected and requires a password before the system can read or extract the necessary information from its contents. Please enter the document password to allow the system to access and process the required information.</p>' +
      '  <p class="pdfpw-file" data-pdfpw-name></p>' +
      '  <div class="pdfpw-field">' +
      '    <label for="pdfpw-input">Document password</label>' +
      '    <input type="password" id="pdfpw-input" autocomplete="off" spellcheck="false" maxlength="128" aria-describedby="pdfpw-error" data-pdfpw-input>' +
      '    <p class="pdfpw-error" id="pdfpw-error" role="alert" data-pdfpw-error hidden></p>' +
      '    <label class="pdfpw-show"><input type="checkbox" data-pdfpw-show> Show password</label>' +
      '  </div>' +
      '  <footer class="rpop-actions">' +
      '    <button type="button" class="rpop-dismiss" data-pdfpw-cancel>Cancel</button>' +
      '    <button type="submit" class="rpop-open" data-pdfpw-unlock>Unlock Document</button>' +
      '  </footer>' +
      '</form>';
    document.body.appendChild(dialog);
    field = dialog.querySelector("[data-pdfpw-input]");
    error = dialog.querySelector("[data-pdfpw-error]");
    name = dialog.querySelector("[data-pdfpw-name]");
    show = dialog.querySelector("[data-pdfpw-show]");

    show.addEventListener("change", function () { field.type = show.checked ? "text" : "password"; });
    field.addEventListener("input", function () { error.hidden = true; field.removeAttribute("aria-invalid"); });
    dialog.querySelector("form").addEventListener("submit", function (event) {
      event.preventDefault();
      if (!field.value) {
        error.textContent = "Enter the document password.";
        error.hidden = false; field.setAttribute("aria-invalid", "true"); field.focus();
        return;
      }
      finish(field.value);
    });
    dialog.querySelector("[data-pdfpw-cancel]").addEventListener("click", function () { finish(null); });
    dialog.addEventListener("cancel", function (event) { event.preventDefault(); finish(null); });  // Esc
  }

  function finish(value) {
    var resolve = pending;
    pending = null;
    field.value = "";
    if (dialog.open) { dialog.close(); }
    if (resolve) { resolve(value); }
  }

  window.askPdfPassword = function (fileName, wrong) {
    if (!dialog) { build(); }
    if (pending) { finish(null); }
    return new Promise(function (resolve) {
      pending = resolve;
      name.textContent = fileName;
      field.value = ""; field.type = "password"; show.checked = false;
      error.textContent = wrong ? "The password is incorrect. Try again." : "";
      error.hidden = !wrong;
      if (wrong) { field.setAttribute("aria-invalid", "true"); } else { field.removeAttribute("aria-invalid"); }
      if (typeof dialog.showModal === "function") { dialog.showModal(); } else { dialog.setAttribute("open", ""); }
      field.focus();
    });
  };
})();
